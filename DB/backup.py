from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, NamedTuple
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from duckdb import connect as connect_duckdb, Error as DuckDBError, InterruptException

from Config.GlobalConf import GlobalConf, DefaultParams

from DB.db import DB


class BackupError(Exception):
    """A backup or a restore did not work, the database in use is unchanged"""


class BackupCancelled(BackupError):
    """A backup or a restore was cancelled, the database in use is unchanged"""


class Backup(NamedTuple):
    """A backup file"""

    path: Path
    time: datetime
    size: int


def verifyDatabase(path: Path) -> dict[str, int]:
    """
    Opens a database file read-only and reads all its data. DuckDB checks the checksum of every block that is read, so this
    finds damaged files.

    :param path: path of database file
    :returns: number of rows of every table as dictionary of {table name: rows}
    """

    connection = connect_duckdb(str(path), read_only=True)
    try:
        tables = [row[0] for row in connection.execute(
            '''SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() AND table_schema = 'main';'''
        ).fetchall()]
        return {table: connection.execute(f'''SELECT count(*), bit_xor(hash(COLUMNS(*))) FROM "{table}";''').fetchone()[0] for table in tables}
    finally:
        connection.close()


class DatabaseBackup:
    """
    Backups of the database in the backup folder next to the database file.

    A backup is made while the database is in use: DuckDB copies a consistent state into a new file and the logging continues
    meanwhile (file copies of a database in use could be damaged). Unfinished files have the ending ".part", so a backup in the list
    is always complete. Only one operation at a time, <create> and <prepareRestore> can run in a background thread.

    :param database: database
    """

    alias = 'ion_commander_backup'
    extensions = ('.duckdb', '.duckdb.zip')
    chunk_size = 1024 * 1024
    # the row count of this table can get smaller while a backup is made (names of gauges can be reassigned)
    changing_tables = ('Labels', )

    def __init__(self, database: DB):
        self.database = database
        self.folder = database.database_path.parent / DefaultParams.db_backup_folder
        self.cancelled = False
        self.cursor = None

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

    def _checkFreeSpace(self, size: int):
        """
        Raises <BackupError> if there is not enough free space in the backup folder

        :param size: needed size in bytes
        """

        free = shutil.disk_usage(self.folder).free
        if free < size * 1.1:
            raise BackupError(f'Not enough free disk space: {size * 1.1 / 1024 ** 3:.1f} GB are needed, only {free / 1024 ** 3:.1f} GB are free.')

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
            tables = [row[0] for row in cursor.execute(
                '''SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() AND table_schema = 'main';'''
            ).fetchall()]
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
        self._checkFreeSpace(self.database.getSize())

        name = f'{self.database.database_path.stem}_{datetime.now():%Y-%m-%d_%H-%M-%S}.duckdb'
        copy = self.folder / f'{name}.part'
        archive = self.folder / f'{name}.zip.part'
        unfinished = (copy, copy.with_name(f'{copy.name}.wal'), archive)
        GlobalConf.logger.info(f'Backup: Creating backup "{name}", compress = {compress}')

        try:
            rows = self._copyDatabase(copy)

            copied_rows = verifyDatabase(copy)
            for table, count in rows.items():
                if table not in copied_rows or (table not in self.changing_tables and copied_rows[table] < count):
                    raise BackupError(f'The backup is not complete: table "{table}" has {copied_rows.get(table)} rows instead of at least {count}.')

            if not compress:
                target = self.folder / name
                os.replace(copy, target)
            else:
                with ZipFile(archive, 'w', ZIP_DEFLATED, allowZip64=True) as zip_file, copy.open('rb') as source, zip_file.open(name, 'w', force_zip64=True) as zip_target:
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
        First part of a restore, the database in use is not touched: copies or unpacks the backup next to the database file and
        checks that it is a readable database with the tables of this program.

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
                    self._checkFreeSpace(members[0].file_size)
                    # written to our own path, the path inside of the zip file is not used
                    with zip_file.open(members[0]) as source, prepared.open('wb') as target:
                        self._copyStream(source, target)
            else:
                self._checkFreeSpace(backup.stat().st_size)
                with backup.open('rb') as source, prepared.open('wb') as target:
                    self._copyStream(source, target)

            rows = verifyDatabase(prepared)
            known_tables = {table.name for table in self.database.tables} | {'Pressure'}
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
        Second part of a restore, must be called in the thread that uses the database: the database in use is moved into the backup folder
        (so nothing is lost), the prepared file takes its place and is opened. If this does not work, the old database is put back.

        :param prepared: path of the file from <prepareRestore>
        :returns: path of the moved database that was in use until now
        """

        database_path = self.database.database_path
        wal_path = database_path.with_name(f'{database_path.name}.wal')
        self.folder.mkdir(parents=True, exist_ok=True)
        saved_path = self.folder / f'before_restore_{datetime.now():%Y-%m-%d_%H-%M-%S}_{database_path.name}'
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
            self.database.setUp()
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
            self.database.setUp()
            self._remove(prepared)
            raise BackupError(f'The backup could not be opened, the old database is used again: {error}') from error

        GlobalConf.logger.info(f'Backup: Database restored, the old database was moved to "{saved_path}"')
        return saved_path
