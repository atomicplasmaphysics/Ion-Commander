from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, NamedTuple
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from duckdb import Error as DuckDBError, InterruptException, DuckDBPyConnection


from Config.GlobalConf import GlobalConf, DefaultParams

from DB.db import DB, PressureTable, verifyDatabase


class BackupError(Exception):
    """A backup or a restore did not work, the database in use is unchanged"""


class BackupCancelled(BackupError):
    """A backup or a restore was cancelled, the database in use is unchanged"""


class Backup(NamedTuple):
    """A backup file"""

    path: Path
    time: datetime
    size: int


class DatabaseBackup:
    """
    Backups of the database in the backup folder next to the database file.
    DuckDB copies a consistent state while the logging continues (a file copy of a database in use could be damaged).
    Unfinished files end with ".part". Only one operation at a time, <create> and <prepareRestore> can run in a thread.

    :param database: database
    """

    alias = 'ion_commander_backup'
    extensions = ('.duckdb', '.duckdb.zip')
    chunk_size = 1024 * 1024
    # row count can get smaller during a backup (names of gauges can be reassigned)
    changing_tables = ('Labels', )

    def __init__(self, database: DB):
        self.database = database
        self.folder = database.database_path.parent / DefaultParams.db_backup_folder
        self.cancelled = False
        self.cursor: DuckDBPyConnection | None = None

    def list(self) -> list[Backup]:
        """Returns all backups in the backup folder (also the ones in subfolders), newest first"""

        backups = []
        if self.folder.is_dir():
            for path in self.folder.rglob('*'):
                if path.is_file() and path.name.endswith(self.extensions):
                    stat = path.stat()
                    backups.append(Backup(path, datetime.fromtimestamp(stat.st_mtime), stat.st_size))
        return sorted(backups, key=lambda backup: backup.time, reverse=True)

    def cancel(self):
        """Cancels the running backup or preparation of a restore, can be called from any thread"""

        self.cancelled = True
        cursor = self.cursor
        if cursor is not None:
            try:
                cursor.interrupt()
            except DuckDBError as error:
                GlobalConf.logger.warning(f'Backup: Could not interrupt the database: {error}')

    @staticmethod
    def _checkFreeSpace(folder: Path, size: int):
        """
        Raises <BackupError> if there is not enough free space

        :param folder: folder where the file is written
        :param size: needed size in bytes
        """

        free = shutil.disk_usage(folder).free
        needed = size * 1.1
        if free < needed:
            raise BackupError(f'Not enough free disk space: {needed / 1024 ** 3:.1f} GB are needed, only {free / 1024 ** 3:.1f} GB are free.')

    def _copyStream(self, source: BinaryIO, target: BinaryIO):
        """
        Copies a file in chunks, can be cancelled

        :param source: file to read from
        :param target: file to write to
        """

        while chunk := source.read(self.chunk_size):
            if self.cancelled:
                raise BackupCancelled('Cancelled')
            target.write(chunk)

    @staticmethod
    def _remove(*paths: Path):
        """
        Removes unfinished files

        :param paths: paths of files
        """

        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                GlobalConf.logger.warning(f'Backup: Could not remove "{path}": {error}')

    def _copyDatabase(self, target: Path) -> dict[str, int]:
        """
        Copies the current state of the database in use into a new file

        :param target: path of new database file
        :returns: number of rows of every table before the copy was started
        """

        cursor = self.database.connection.cursor()
        self.cursor = cursor
        attached = False
        try:
            source = cursor.execute('SELECT current_database();').fetchone()[0]
            query = '''
                SELECT table_name FROM information_schema.tables
                WHERE table_catalog = current_database() AND table_schema = 'main';
            '''
            tables = [row[0] for row in cursor.execute(query).fetchall()]
            rows = {table: cursor.execute(f'''SELECT count(*) FROM "{table}";''').fetchone()[0] for table in tables}

            target_sql = str(target).replace("'", "''")
            cursor.execute(f"""ATTACH '{target_sql}' AS {self.alias};""")
            attached = True
            cursor.execute(f'''COPY FROM DATABASE "{source}" TO {self.alias};''')
            cursor.execute(f'''DETACH {self.alias};''')
            attached = False
            return rows
        except InterruptException:
            raise BackupCancelled('Cancelled') from None
        finally:
            self.cursor = None
            if attached:
                try:
                    cursor.execute(f'''DETACH {self.alias};''')
                except DuckDBError as error:
                    GlobalConf.logger.warning(f'Backup: Could not detach the unfinished backup: {error}')
            cursor.close()

    def create(self, compress: bool = False) -> Path:
        """
        Creates a backup of the database. The copy is read again and compared before it gets its final name.

        :param compress: store the backup as zip file
        :returns: path of the backup
        """

        self.cancelled = False
        self.folder.mkdir(parents=True, exist_ok=True)
        self._checkFreeSpace(self.folder, self.database.getSize())

        name = f'{self.database.database_path.stem}_{datetime.now():%Y-%m-%d_%H-%M-%S}.duckdb'
        copy = self.folder / f'{name}.part'
        archive = self.folder / f'{name}.zip.part'
        unfinished = (copy, copy.with_name(f'{copy.name}.wal'), archive)
        GlobalConf.logger.info(f'Backup: Creating backup "{name}", compress = {compress}')

        try:
            rows = self._copyDatabase(copy)

            copied_rows = verifyDatabase(copy)
            for table, count in rows.items():
                missing = table not in copied_rows
                if missing or (table not in self.changing_tables and copied_rows[table] < count):
                    raise BackupError(f'The backup is not complete: table "{table}" has {copied_rows.get(table)} rows instead of at least {count}.')

            if not compress:
                target = self.folder / name
                os.replace(copy, target)
            else:
                with ZipFile(archive, 'w', ZIP_DEFLATED, allowZip64=True) as zip_file:
                    with copy.open('rb') as source, zip_file.open(name, 'w', force_zip64=True) as zip_target:
                        self._copyStream(source, zip_target)
                target = self.folder / f'{name}.zip'
                os.replace(archive, target)
                self._remove(copy)
        except (DuckDBError, OSError, BadZipFile) as error:
            self._remove(*unfinished)
            raise BackupError(str(error)) from error
        except BackupError:
            self._remove(*unfinished)
            raise

        GlobalConf.logger.info(f'Backup: Created "{target}" with {target.stat().st_size} bytes, rows: {copied_rows}')
        return target

    def prepareRestore(self, backup: Path) -> Path:
        """
        First part of a restore, the database in use is not touched: copies or unpacks the backup next to the
        database file and checks that it is a readable database with the tables of this program.

        :param backup: path of the backup
        :returns: path of the prepared file for <finishRestore>
        """

        self.cancelled = False
        prepared = self.database.database_path.with_name(f'{self.database.database_path.name}.restore')
        GlobalConf.logger.info(f'Backup: Preparing restore of "{backup}"')

        try:
            if backup.name.endswith('.zip'):
                with ZipFile(backup) as zip_file:
                    members = [member for member in zip_file.infolist() if member.filename.endswith('.duckdb')]
                    if len(members) != 1:
                        raise BackupError(f'"{backup.name}" does not contain exactly one database file.')
                    self._checkFreeSpace(prepared.parent, members[0].file_size)
                    # written to our own path, the path inside of the zip file is not used
                    with zip_file.open(members[0]) as source, prepared.open('wb') as target:
                        self._copyStream(source, target)
            else:
                self._checkFreeSpace(prepared.parent, backup.stat().st_size)
                with backup.open('rb') as source, prepared.open('wb') as target:
                    self._copyStream(source, target)

            rows = verifyDatabase(prepared)
            known_tables = {table.name for table in self.database.tables} | set(PressureTable.legacy_tables)
            if not known_tables & set(rows):
                raise BackupError(f'"{backup.name}" is not a database of this program, it has the tables: {", ".join(rows) or "none"}')
        except (DuckDBError, OSError, BadZipFile) as error:
            self._remove(prepared)
            raise BackupError(f'"{backup.name}" can not be used: {error}') from error
        except BackupError:
            self._remove(prepared)
            raise

        GlobalConf.logger.info(f'Backup: Restore of "{backup}" is prepared, rows: {rows}')
        return prepared

    def finishRestore(self, prepared: Path) -> Path:
        """
        Second part of a restore, must be called in the thread that uses the database: the database in use is moved
        into the backup folder, the prepared file takes its place and is opened. If this fails, the old one is put back.

        :param prepared: path of the file from <prepareRestore>
        :returns: path of the moved database that was in use until now
        """

        database_path = self.database.database_path
        wal_path = database_path.with_name(f'{database_path.name}.wal')
        self.folder.mkdir(parents=True, exist_ok=True)
        saved_name = f'before_restore_{datetime.now():%Y-%m-%d_%H-%M-%S}_{database_path.name}'
        saved_path = self.folder / saved_name
        saved_wal_path = saved_path.with_name(f'{saved_path.name}.wal')

        self.database.close()
        restored = False
        try:
            os.replace(database_path, saved_path)
            if wal_path.exists():
                os.replace(wal_path, saved_wal_path)
            os.replace(prepared, database_path)
            restored = True
            self.database.connect()
            # the backup still exists, so no copy is needed if old data is moved to a new table
            self.database.setUp(backup_before_migration=False)
        except Exception as error:
            GlobalConf.logger.error(f'Backup: Restore failed, putting the old database back: {error}')
            if self.database.connection is not None:
                self.database.close()
            if saved_path.exists():
                if restored:
                    self._remove(wal_path)
                    os.replace(database_path, prepared)
                os.replace(saved_path, database_path)
                if saved_wal_path.exists():
                    os.replace(saved_wal_path, wal_path)
            self.database.connect()
            self.database.setUp(backup_before_migration=False)
            self._remove(prepared)
            raise BackupError(f'The backup could not be opened, the old database is used again: {error}') from error

        GlobalConf.logger.info(f'Backup: Database restored, the old database was moved to "{saved_path}"')
        return saved_path


def main():
    """Lists the backups of the database (only reads, the GUI must be closed)"""

    database = DB(no_setup=True)
    try:
        for backup in DatabaseBackup(database).list():
            print(f'{backup.time:%Y-%m-%d %H:%M:%S}  {backup.size / 1024 ** 2:10.1f} MB  {backup.path}')
    finally:
        database.close()


if __name__ == '__main__':
    main()
