from __future__ import annotations
from sqlite3 import connect as connect_sqlite3, OperationalError, Connection, Cursor
from duckdb import connect as connect_duckdb, CatalogException, DuckDBPyConnection, Error as DuckDBError

from datetime import datetime, timedelta
from pathlib import Path
from shutil import copy2, disk_usage
import os

from enum import Enum, auto
from math import isfinite, sqrt, log10, pi
from time import time, sleep
from random import random
import logging

import numpy as np


from Config.GlobalConf import GlobalConf, DefaultParams


def verifyDatabase(path: Path) -> dict[str, int]:
    """
    Opens a database file read-only and reads all its data, DuckDB checks the checksum of every block it reads

    :param path: path of database file
    :returns: number of rows of every table as dictionary of {table name: rows}
    """

    connection = connect_duckdb(str(path), read_only=True)
    try:
        query = '''
            SELECT table_name FROM information_schema.tables
            WHERE table_catalog = current_database() AND table_schema = 'main';
        '''
        tables = [row[0] for row in connection.execute(query).fetchall()]

        rows = {}
        for table in tables:
            rows[table] = connection.execute(f'''SELECT count(*), bit_xor(hash(COLUMNS(*))) FROM "{table}";''').fetchone()[0]
        return rows
    finally:
        connection.close()


class Tables:
    """
    Metadata for tables
    """

    name = ''
    # name shown in the GUI (the name of the table if empty)
    title = ''
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
    }
    index = ''
    # History shows one entry per label instead of per column (e.g. a gauge that moved to another chamber)
    track_names = False
    # columns of old databases that are not used anymore, they stay untouched
    legacy_columns = []

    def __init__(self):
        self.variables = []
        self.title = self.title or self.name

        if not self.name:
            raise ValueError('No name defined')
        if not self.structure:
            raise ValueError(f'Table "{self.name}" has no structure')

        if ' ' in self.name:
            raise ValueError(f'Name {self.name} cannot have a space inside')

        for variable, variable_type in self.structure.items():
            if 'DEFAULT' not in variable_type:
                self.variables.append(variable)

    def columnNames(self) -> list[str]:
        """Returns the column names"""
        return list(self.structure.keys())

    def createTable(self) -> str:
        """SQL query to create table"""
        table_string = ''
        for variable, variable_type in self.structure.items():
            table_string += f' {variable} {variable_type},\n'

        return f'''CREATE TABLE {self.name} (\n{table_string[:-2]}\n);'''

    def _indexName(self) -> str:
        """Returns name of index"""
        return f'idx_{self.name.lower()}_{self.index.lower()}'

    def createIndex(self) -> str:
        """SQL query to create index"""
        if not self.index:
            return ''
        return f'''CREATE INDEX IF NOT EXISTS {self._indexName()} ON {self.name}({self.index})'''

    def existsTable(self) -> str:
        """SQL query if table exists"""
        return f'''SELECT * FROM {self.name} LIMIT 1;'''

    def existsIndex(self) -> str:
        """SQL query if index exists"""
        if not self.index:
            return ''
        return f'''SELECT name FROM sqlite_master WHERE type='index' AND name='{self._indexName()}';'''

    def columns(self) -> str:
        """SQL query for column names"""
        return f'''PRAGMA table_info({self.name})'''

    def alterAdd(self, columns: list[str]) -> str:
        """
        SQL query to alter the table and add given columns

        :param columns: list of columns
        """

        add_structure = dict()
        for column in columns:
            if column not in self.structure.keys():
                raise ValueError(f'Column "{column}" not in structure of table "{self.name}"')
            add_structure[column] = self.structure[column]

        table_string = ''
        for variable, variable_type in add_structure.items():
            table_string += f'ADD {variable} {variable_type},\n'

        return f'''ALTER TABLE {self.name}\n{table_string[:-2]};'''

    def alterRemove(self, columns: list[str]) -> str:
        """
        SQL query to alter the table and remove given columns

        :param columns: list of columns
        """

        table_string = ''
        for column in columns:
            table_string += f'DROP COLUMN {column},\n'

        return f'''ALTER TABLE {self.name}\n{table_string[:-2]};'''

    def insert(self, *args) -> str:
        """SQL query to insert"""

        if len(args) != len(self.variables):
            raise AttributeError(f'Table "{self.name}" expects {len(self.variables)} arguments, but {len(args)} arguments are provided')

        values = ','.join([self.sqlValue(arg) for arg in args])
        return f'''INSERT INTO {self.name} ({','.join(self.variables)}) VALUES ({values});'''

    @staticmethod
    def sqlValue(value: object) -> str:
        """Converts a value to SQL, None, nan and inf are stored as NULL (they would break the query)"""

        if value is None:
            return 'NULL'
        if isinstance(value, float) and not isfinite(value):
            return 'NULL'
        return str(value)

    def insertParameterized(self) -> str:
        """SQL query to insert with placeholders (use for strings, values are passed separately)"""

        placeholders = ','.join(['?'] * len(self.variables))
        return f'''INSERT INTO {self.name} ({','.join(self.variables)}) VALUES ({placeholders});'''

    def get(
        self,
        column_ids: tuple[int],
        start_time: int | None,
        end_time: int | None,
        bucket_seconds: int | None = None,
        envelope: bool = False,
        where: str = ''
    ) -> tuple[list, str]:
        """
        SQL query to get columns of data within given timeframe

        :param column_ids: ids of columns
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param bucket_seconds: if > 1 and the first column is "Time", the data is averaged in time buckets of this size
        :param envelope: with buckets: avg, min and max of every column (Time, c1, c1_min, c1_max, c2, ...)
        :param where: additional SQL condition

        :returns: list of columns, sql query
        """

        if not column_ids:
            raise ValueError('No columns provided')
        column_names = []
        column_names_all = list(self.structure.keys())
        for column_id in column_ids:
            if column_id < 0 or column_id >= len(column_names_all):
                raise ValueError(f'Column id ({column_id}) is invalid, must be in range (0 .. {len(column_names_all)})')
            column_names.append(column_names_all[column_id])

        conditions = [where] if where else []
        if start_time is not None:
            conditions.append(f'Time >= {int(start_time)}')
        if end_time is not None:
            conditions.append(f'Time <= {int(end_time)}')
        condition = ' AND '.join(conditions)
        if condition:
            condition = f' WHERE {condition}'

        if bucket_seconds is not None and int(bucket_seconds) > 1 and column_names[0] == 'Time':
            bucket_seconds = int(bucket_seconds)
            # "Time - Time % x" works for sqlite3 and duckdb (integer division differs between them)
            selection = [f'Time - (Time % {bucket_seconds}) AS Time']
            for column_name in column_names[1:]:
                selection.append(f'avg({column_name}) AS {column_name}')
                if envelope:
                    selection.append(f'min({column_name}) AS {column_name}_min')
                    selection.append(f'max({column_name}) AS {column_name}_max')
            return column_names, f'''SELECT {', '.join(selection)} FROM {self.name}{condition} GROUP BY 1 ORDER BY 1;'''

        return column_names, f'''SELECT {', '.join(column_names)} FROM {self.name}{condition};'''


class PressureTable(Tables):
    """
    Pressures of all gauges, one row per reading with the id of the gauge ("ADC 1", "RS485 3").
    The names of the gauges are labels in <LabelsTable>, so renaming a gauge does not touch the data.
    A reading without a pressure is stored as NULL (a gap in the History).
    """

    name = 'PressureReadings'
    title = 'Pressure'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Gauge': 'VARCHAR',
        'Pressure': 'FLOAT',
    }
    track_names = True

    # old tables with one column per gauge {table name: {column name: id of gauge}}, see <DB.migratePressure>
    legacy_tables = {
        'Pressure': {'PITBUL': 'ADC 1', 'LSD': 'ADC 2', 'ESD': 'ADC 3', 'Prevac': 'ADC 4'},
        'PressureRS485': {f'Gauge{address:02d}': f'RS485 {address}' for address in range(1, 17)},
    }

    def __init__(self):
        super().__init__()

    @staticmethod
    def gaugeADC(channel: int) -> str:
        """Returns id of the gauge on a channel of the ADC"""
        return f'ADC {channel + 1}'

    @staticmethod
    def gaugeRS485(address: int) -> str:
        """Returns id of the gauge with an address on the RS485 bus"""
        return f'RS485 {address}'

    @staticmethod
    def gaugeSortKey(gauge: str) -> tuple[str, int, str]:
        """Returns key to sort the ids of gauges by connection and number"""
        connection, _, number = gauge.rpartition(' ')
        return connection, int(number) if number.isdigit() else 0, gauge


class PSUTable(Tables):
    """Voltages and currents of the PSU channels"""

    name = 'PSU'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Channel0_Voltage': 'FLOAT default 0',
        'Channel0_Current': 'FLOAT default 0',
        'Channel1_Voltage': 'FLOAT default 0',
        'Channel1_Current': 'FLOAT default 0',
        'Channel2_Voltage': 'FLOAT default 0',
        'Channel2_Current': 'FLOAT default 0',
        'Channel3_Voltage': 'FLOAT default 0',
        'Channel3_Current': 'FLOAT default 0',
    }

    def __init__(self):
        super().__init__()


class LaserTable(Tables):
    """States and readings of the laser"""

    name = 'Laser'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Shutter': 'INTEGER default 0',
        'Pulsing': 'INTEGER default 0',
        'Status': 'INTEGER default 0',
        'Chiller_Temperature': 'FLOAT default 0',
        'Chiller_Set_Temperature': 'FLOAT default 0',
        'Baseplate_Temperature': 'FLOAT default 0',
        'Chiller_Flow': 'FLOAT default 0',
        'Chiller_Pressure': 'FLOAT default 0',
        'Amplifier_Repetition_Rate': 'FLOAT default 0',
        'Pulse_Width': 'INTEGER default 0',
        'Repetition_Rate_Divisor': 'INTEGER default 0',
        'Seeder_Bursts': 'INTEGER default 0',
        'RF_Level': 'FLOAT default 0',
    }

    def __init__(self):
        super().__init__()


class PowerMeterTable(Tables):
    """Readings of the power meter"""

    name = 'PowerMeter'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Power': 'FLOAT default 0',
        'Power_dBm': 'FLOAT default 0',
        'Current': 'FLOAT default 0',
        'Irradiance': 'FLOAT default 0',
        'Beam_Diameter': 'FLOAT default 0',
        'Attenuation': 'FLOAT default 0',
        'Averaging': 'INTEGER default 0',
        'Wavelength': 'INTEGER default 0',
    }

    def __init__(self):
        super().__init__()


class EBISTable(Tables):
    """Voltages and currents of the EBIS channels and the cathode heating"""

    name = 'EBIS'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Cathode_Voltage': 'FLOAT default 0',
        'Cathode_Current': 'FLOAT default 0',
        'DT1_Voltage': 'FLOAT default 0',
        'DT1_Current': 'FLOAT default 0',
        'DT2_Voltage': 'FLOAT default 0',
        'DT2_Current': 'FLOAT default 0',
        'DT3_Voltage': 'FLOAT default 0',
        'DT3_Current': 'FLOAT default 0',
        'Repeller_Voltage': 'FLOAT default 0',
        'Repeller_Current': 'FLOAT default 0',
        'Heating_Voltage': 'FLOAT default 0',
        'Heating_Current': 'FLOAT default 0',
    }

    def __init__(self):
        super().__init__()


class ElectrometerTable(Tables):
    """
    Current of the electrometer. With zero check on (input shunted) the reading is not the input current: Current is
    NULL, Zero_Check is 1 and the reading is in Zero_Check_Current (older rows: NULL in both)
    """

    name = 'Electrometer'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Current': 'FLOAT default 0',
        # added later: without a default, so older rows are NULL
        'Zero_Check': 'INTEGER',
        'Zero_Check_Current': 'FLOAT',
    }

    def __init__(self):
        super().__init__()


class DelayStageTable(Tables):
    """Delay of the delay stage in ps"""

    name = 'DelayStage'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Delay': 'DOUBLE default 0',
    }
    legacy_columns = ['Position']

    def __init__(self):
        super().__init__()


class CameraTable(Tables):
    """
    Beam on the camera (only logged while "Log beam" is on in the camera panel), positions and widths in pixels and
    in µm (with the scale line of the camera panel switched on, else NULL). Without a beam the centroid and the FWHM
    are NULL (a gap in the History).
    """

    name = 'Camera'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Centroid_X': 'FLOAT default 0',
        'Centroid_Y': 'FLOAT default 0',
        'FWHM_X': 'FLOAT default 0',
        'FWHM_Y': 'FLOAT default 0',
        'Maximum': 'FLOAT default 0',
        'Saturation': 'FLOAT default 0',
        # added later: without a default, so older rows are NULL
        'Centroid_X_um': 'FLOAT',
        'Centroid_Y_um': 'FLOAT',
        'FWHM_X_um': 'FLOAT',
        'FWHM_Y_um': 'FLOAT',
    }

    def __init__(self):
        super().__init__()


class EventsTable(Tables):
    """
    Events like interlock trips, (lost) connections or script starts.
    Not shown as plottable data, but marked in the History plots.
    """

    name = 'Events'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Source': 'VARCHAR',
        'Type': 'VARCHAR',
        'Message': 'VARCHAR',
        'Value': 'DOUBLE',
    }

    def __init__(self):
        super().__init__()


class LabelsTable(Tables):
    """
    Human readable labels (and units) of the data columns.

    The column names of the data tables are stable ids that should never change. If something is renamed in the GUI
    (e.g. a pressure gauge), only a new row with the new label is added here (valid from <Time> on).
    This keeps the old data usable and the History tab shows the current label.
    """

    name = 'Labels'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'TableName': 'VARCHAR',
        'ColumnName': 'VARCHAR',
        'Label': 'VARCHAR',
        'Unit': 'VARCHAR',
    }

    def __init__(self):
        super().__init__()


class DatabaseInfoTable(Tables):
    """
    Information about the database itself, e.g. which migrations are done
    """

    name = 'DatabaseInfo'
    structure = {
        'Time': '''BIGINT DEFAULT CAST(EXTRACT(EPOCH FROM now()) AS BIGINT)''',
        'Name': 'VARCHAR',
        'Value': 'VARCHAR',
    }

    def __init__(self):
        super().__init__()


class DB:
    """
    Database class for storing and accessing data in the database

    :param commit_time_interval: interval in seconds until database will be committed if a query is executed
    :param no_setup: no setup at startup
    :param debug: if debug is enabled
    :param db_file: use given database file (use empty for default one)
    :param db_type: use database query language <DBType>
    """

    class DBType(Enum):
        """Supported database types"""

        SQLITE3 = auto()
        DUCKDB = auto()

    default_last_seconds = 300
    pressure_migrated_name = 'pressure_migrated'
    legacy_pressure_deleted_name = 'legacy_pressure_deleted'

    def __init__(
        self,
        commit_time_interval: int = 300,
        no_setup: bool = False,
        debug: bool = False,
        db_file: str = '',
        db_type: DBType = DBType.DUCKDB
    ):
        self.commit_time_interval = commit_time_interval
        self.debug = debug

        if not db_file:
            if db_type == DB.DBType.SQLITE3:
                db_file = DefaultParams.db_file_sqlite3
            elif db_type == DB.DBType.DUCKDB:
                db_file = DefaultParams.db_file_duckdb
            else:
                GlobalConf.logger.error(f'Provided database type "{db_type}" is not supported!')
                raise ValueError(f'Provided database type "{db_type}" is not supported!')

        self.database_path = Path(__file__).parents[1] / DefaultParams.db_folder / db_file
        self.db_type = db_type
        self.connection: Connection | DuckDBPyConnection | None = None
        self.cursor: Cursor | DuckDBPyConnection | None = None
        # set by close(): data that still arrives while the GUI shuts down is dropped without an error
        self.closed = False

        self.connect()

        self.new_commit_time = datetime.now()

        self.pressure_table = PressureTable()
        self.psu_table = PSUTable()
        self.laser_table = LaserTable()
        self.power_meter_table = PowerMeterTable()
        self.ebis_table = EBISTable()
        self.electrometer_table = ElectrometerTable()
        self.delay_stage_table = DelayStageTable()
        self.camera_table = CameraTable()
        self.tables = [
            self.pressure_table,
            self.psu_table,
            self.laser_table,
            self.power_meter_table,
            self.ebis_table,
            self.electrometer_table,
            self.delay_stage_table,
            self.camera_table
        ]

        # tables with meta information (not plottable in the History tab)
        self.events_table = EventsTable()
        self.labels_table = LabelsTable()
        self.info_table = DatabaseInfoTable()
        self.meta_tables = [
            self.events_table,
            self.labels_table,
            self.info_table
        ]

        # cache of the latest labels {table_name: {column_name: (label, unit)}}
        self.labels_cache: dict[str, dict[str, tuple[str, str]]] = {}

        # why the old pressure data could not be moved to the new table (tried again at the next start)
        self.migration_error = ''
        # cursor of a running check or delete of the old pressure tables (to interrupt it)
        self.legacy_pressure_cursor: DuckDBPyConnection | None = None

        if not no_setup:
            self.setUp()

    def connect(self):
        """Opens the database file"""

        try:
            if self.db_type == DB.DBType.SQLITE3:
                self.connection = connect_sqlite3(self.database_path)
            elif self.db_type == DB.DBType.DUCKDB:
                self.connection = connect_duckdb(self.database_path)
            else:
                GlobalConf.logger.error(f'Provided database type "{self.db_type}" is not supported!')
                raise ValueError(f'Provided database type "{self.db_type}" is not supported!')
            GlobalConf.logger.info(f'Using database system "{self.db_type}"')

            self.cursor = self.connection.cursor()
            self.closed = False

        except (OperationalError, CatalogException) as error:
            GlobalConf.logger.error(f'DB: Can not connect to database in file "{self.database_path}" because: {error}')

        # the labels can be different in a restored database
        self.labels_cache = {}

    def isOpen(self) -> bool:
        """Returns if the database can be used (logs an error if not, unless it was closed on purpose)"""

        if self.connection is not None and self.cursor is not None:
            return True
        if self.closed:
            GlobalConf.logger.debug('DB: already closed, query skipped')
        else:
            GlobalConf.logger.error('DB: connection or cursor is None')
        return False

    def _execute(self, query: str, force_commit: bool = False):
        """
        Executes the SQL query and writes to database if timer is reached

        :param query: SQL query to be executed
        :param force_commit: forces a commit
        """

        if not self.isOpen():
            return

        if self.debug:
            GlobalConf.logger.debug(f'DB query: {query}')
        self.cursor.execute(query)

        now = datetime.now()
        if not force_commit:
            if now <= self.new_commit_time:
                return
        self.connection.commit()
        self.new_commit_time = now + timedelta(seconds=self.commit_time_interval)

    def _executeParameterized(self, query: str, parameters: list | tuple, force_commit: bool = False):
        """
        Executes the SQL query with parameters (needed for strings) and writes to database if timer is reached

        :param query: SQL query with "?" placeholders
        :param parameters: values for the placeholders
        :param force_commit: forces a commit
        """

        if not self.isOpen():
            return

        if self.debug:
            GlobalConf.logger.debug(f'DB query: {query} with {parameters}')
        self.cursor.execute(query, parameters)

        now = datetime.now()
        if not force_commit and now <= self.new_commit_time:
            return
        self.connection.commit()
        self.new_commit_time = now + timedelta(seconds=self.commit_time_interval)

    def _executeReturn(self, query: str, force_commit: bool = False) -> list:
        """
        Executes the SQL query, writes to database if timer is reached and returns result.

        :param query: SQL query to be executed
        :param force_commit: forces a commit
        :return: list of results
        """

        if not self.isOpen():
            return []

        self._execute(query, force_commit)
        return self.cursor.fetchall()

    def _commit(self):
        """Commits to database"""

        if not self.isOpen():
            return

        self.connection.commit()
        self.new_commit_time = datetime.now() + timedelta(seconds=self.commit_time_interval)

    def deleteAllTables(self):
        """Deletes all tables on the database"""

        if not self.isOpen():
            return

        self._execute('''SELECT name FROM sqlite_master WHERE type='table';''')
        tables = self.cursor.fetchall()

        for table in tables:
            self._execute(f'''DROP TABLE IF EXISTS {table[0]};''')

        self.connection.commit()

    def setUp(self, backup_before_migration: bool = True):
        """
        Sets up all tables

        :param backup_before_migration: makes a copy of the database file if old data has to be moved to a new table
        """

        migrate = self.needsPressureMigration()
        self.migration_error = ''
        if migrate and backup_before_migration:
            try:
                self.backupBeforeMigration()
            except (DuckDBError, OSError) as error:
                migrate = False
                self.migration_error = f'No copy of the database could be made before moving the data: {error}'
                GlobalConf.logger.error(f'DB: {self.migration_error}')

        for table in self.tables + self.meta_tables:
            # check if table exists and if not create it
            try:
                self._execute(table.existsTable())
            except (OperationalError, CatalogException):
                GlobalConf.logger.info(f'DB: Table "{table.name}" did not exist, will create it...')
                self._execute(table.createTable())

            # columns that were added to the structure later are added to an existing table (one by one for duckdb)
            result = [res[1] for res in self._executeReturn(table.columns())]
            missing = [column for column in table.columnNames() if column not in result]
            if missing and set(result) - set(table.legacy_columns) <= set(table.columnNames()):
                for column in missing:
                    GlobalConf.logger.info(f'DB: Column "{column}" added to table "{table.name}"')
                    self._execute(f'ALTER TABLE {table.name} ADD COLUMN {column} {table.structure[column]};', True)
                result = [res[1] for res in self._executeReturn(table.columns())]

            # check if table structure is correct
            if set(result) - set(table.legacy_columns) != set(table.columnNames()):
                raise RuntimeError(f'Columns of existing table "{table.name}" of ({result}) do not match required column names ({table.columnNames()}).\nTry to call DB.updateColumns() for updating the columns. You should probably safe the DB beforehand.')

            # check if index exists and if not create it
            index_query = table.existsIndex()
            if index_query:
                self._execute(index_query)
                if not self.cursor.fetchone():
                    GlobalConf.logger.info(f'DB: Index for table "{table.name}" on "{table.index}" did not exist, will create it...')
                    self._execute(table.createIndex())

        if migrate:
            self.migratePressure()

    def existingTables(self) -> list[str]:
        """Returns the names of the tables in the database file"""

        query = '''
            SELECT table_name FROM information_schema.tables
            WHERE table_catalog = current_database() AND table_schema = 'main';
        '''
        return [row[0] for row in self._executeReturn(query)]

    def needsPressureMigration(self) -> bool:
        """Returns if the database has old pressure tables that were not moved to the table with all gauges yet"""

        if self.db_type != DB.DBType.DUCKDB or self.connection is None:
            return False
        tables = self.existingTables()
        if not set(PressureTable.legacy_tables) & set(tables):
            return False
        if self.info_table.name not in tables:
            return True
        return not self._executeReturn(f'''SELECT 1 FROM {self.info_table.name} WHERE Name = '{self.pressure_migrated_name}';''')

    def backupBeforeMigration(self):
        """Closes the database, makes a checked copy of the file in the backup folder and opens the database again"""

        folder_name = f'before_pressure_migration_{datetime.now():%Y-%m-%d_%H-%M-%S}'
        folder = self.database_path.parent / DefaultParams.db_backup_folder / folder_name
        target = folder / self.database_path.name
        part = folder / f'{self.database_path.name}.part'
        GlobalConf.logger.info(f'DB: Copying the database to "{target}" before moving the pressure data')

        self.close()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            size = self.getSize()
            if disk_usage(folder).free < size * 2:
                raise OSError(f'Not enough free disk space, {size * 2 / 1024 ** 3:.1f} GB are needed')
            copy2(self.database_path, part)
            wal_path = self.database_path.with_name(f'{self.database_path.name}.wal')
            if wal_path.exists():
                copy2(wal_path, part.with_name(f'{part.name}.wal'))
            verifyDatabase(part)
            os.replace(part, target)
            if part.with_name(f'{part.name}.wal').exists():
                os.replace(part.with_name(f'{part.name}.wal'), target.with_name(f'{target.name}.wal'))
        except (DuckDBError, OSError):
            part.unlink(missing_ok=True)
            part.with_name(f'{part.name}.wal').unlink(missing_ok=True)
            raise
        finally:
            self.connect()

    def migratePressure(self):
        """
        Copies the readings and names of the old pressure tables (one column per gauge) to the table with all gauges.
        One transaction: either everything is copied and checked, or nothing is changed (tried again at the next start).
        The old tables are not changed, a pressure of 0 (no reading) is copied as NULL.
        """

        started = datetime.now()
        table = self.pressure_table.name
        labels = self.labels_table.name
        cursor = self.connection.cursor()
        cursor.execute('BEGIN TRANSACTION;')
        try:
            existing = self.existingTables()
            for legacy_table, gauges in PressureTable.legacy_tables.items():
                if legacy_table not in existing:
                    continue

                legacy_labels = cursor.execute(
                    f'''SELECT Time, ColumnName, Label, Unit FROM {labels} WHERE TableName = ? ORDER BY Time, rowid;''', (legacy_table, )
                ).fetchall()
                named_columns = {row[1] for row in legacy_labels}

                for column, gauge in gauges.items():
                    value = f'NULLIF("{column}", 0)'
                    # columns of gauges that never existed only have rows without a reading
                    where = '' if column in named_columns else f' WHERE {value} IS NOT NULL'
                    checksum = 'count(*), bit_xor(hash(Time, {}))'
                    expected = cursor.execute(f'''SELECT {checksum.format(value)} FROM "{legacy_table}"{where};''').fetchone()
                    before = cursor.execute(f'''SELECT {checksum.format('Pressure')} FROM {table} WHERE Gauge = ?;''', (gauge, )).fetchone()
                    cursor.execute(f'''INSERT INTO {table} (Time, Gauge, Pressure) SELECT Time, ?, {value} FROM "{legacy_table}"{where};''', (gauge, ))
                    after = cursor.execute(f'''SELECT {checksum.format('Pressure')} FROM {table} WHERE Gauge = ?;''', (gauge, )).fetchone()

                    copied = (after[0] - before[0], (after[1] or 0) ^ (before[1] or 0))
                    if copied != (expected[0], expected[1] or 0):
                        raise RuntimeError(f'Check of "{legacy_table}.{column}" failed: expected {expected}, copied {copied}')

                # a first name from a start with a failed migration is replaced by the old names
                for column in named_columns & set(gauges):
                    cursor.execute(f'''DELETE FROM {labels} WHERE TableName = ? AND ColumnName = ? AND Time = 0;''', (table, gauges[column]))
                for time, column, label, unit in legacy_labels:
                    if column in gauges:
                        cursor.execute(
                            f'''INSERT INTO {labels} (Time, TableName, ColumnName, Label, Unit) VALUES (?, ?, ?, ?, ?);''',
                            (time, table, gauges[column], label, unit)
                        )

            cursor.execute(
                f'''INSERT INTO {self.info_table.name} (Name, Value) VALUES (?, ?);''',
                (self.pressure_migrated_name, GlobalConf.version)
            )
            cursor.execute('COMMIT;')
        except Exception as error:
            try:
                cursor.execute('ROLLBACK;')
            except DuckDBError:
                pass
            self.migration_error = f'The old pressure data could not be moved to the new table: {error}'
            GlobalConf.logger.error(f'DB: {self.migration_error}')
            return
        finally:
            cursor.close()
            self.labels_cache.pop(table, None)

        duration = (datetime.now() - started).total_seconds()
        GlobalConf.logger.info(f'DB: Old pressure data moved to "{table}" in {duration:.1f} s')
        self.insertEvent('Database', 'pressure_migrated', f'Old pressure data moved to "{table}", the old tables are unchanged')

    def legacyPressureTables(self) -> list[str]:
        """Old pressure tables (one column per gauge) that are still in the database"""

        if self.db_type != DB.DBType.DUCKDB or self.connection is None:
            return []
        existing = self.existingTables()
        return [table for table in PressureTable.legacy_tables if table in existing]

    def checkLegacyPressure(self, cursor: DuckDBPyConnection | None = None) -> dict:
        """
        Checks that every reading of the old pressure tables is in the table with all gauges (same time, gauge and
        pressure, a 0 of the old tables is NULL there, duplicates are counted). Only reads, can run in a thread.

        :param cursor: cursor to use (e.g. inside of a transaction), else a new one
        :returns: {'migrated': bool, 'tables': {table: {'rows': int, 'columns': {column: missing readings}}},
                   'missing': int, 'ok': bool}
        """

        own_cursor = cursor is None
        if own_cursor:
            cursor = self.connection.cursor()
            self.legacy_pressure_cursor = cursor
        try:
            tables = self.legacyPressureTables()
            existing = self.existingTables()
            migrated = self.info_table.name in existing and self.pressure_table.name in existing
            if migrated:
                query = f'''SELECT 1 FROM {self.info_table.name} WHERE Name = ?;'''
                migrated = bool(cursor.execute(query, (self.pressure_migrated_name, )).fetchall())

            report = {'migrated': migrated, 'tables': {}, 'missing': 0, 'ok': False}
            if not migrated:
                # nothing to compare with, the tables are only listed
                for legacy_table in tables:
                    rows = cursor.execute(f'''SELECT count(*) FROM "{legacy_table}";''').fetchone()[0]
                    report['tables'][legacy_table] = {'rows': rows, 'columns': {}}
                return report

            table = self.pressure_table.name
            for legacy_table in tables:
                gauges = PressureTable.legacy_tables[legacy_table]
                query = '''
                    SELECT column_name FROM information_schema.columns
                    WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?;
                '''
                columns = {row[0] for row in cursor.execute(query, (legacy_table, )).fetchall()}
                named_columns = {row[0] for row in cursor.execute(
                    f'''SELECT ColumnName FROM {self.labels_table.name} WHERE TableName = ?;''', (legacy_table, )
                ).fetchall()}
                rows = cursor.execute(f'''SELECT count(*) FROM "{legacy_table}";''').fetchone()[0]
                result = {'rows': rows, 'columns': {}}
                for column, gauge in gauges.items():
                    if column not in columns:
                        continue
                    value = f'CAST(NULLIF("{column}", 0) AS FLOAT)'
                    # like the migration: columns of gauges that never had a name only count rows with a reading
                    where = '' if column in named_columns else f' WHERE {value} IS NOT NULL'
                    missing = cursor.execute(f'''
                        WITH old AS (SELECT Time, {value} AS Value, count(*) AS n FROM "{legacy_table}"{where} GROUP BY ALL),
                        new AS (
                            SELECT Time, Pressure AS Value, count(*) AS n FROM {table}
                            WHERE Gauge = ? AND Time BETWEEN (SELECT min(Time) FROM "{legacy_table}") AND (SELECT max(Time) FROM "{legacy_table}")
                            GROUP BY ALL
                        )
                        SELECT coalesce(sum(old.n - coalesce(new.n, 0)), 0) FROM old
                        LEFT JOIN new ON old.Time = new.Time AND old.Value IS NOT DISTINCT FROM new.Value
                        WHERE coalesce(new.n, 0) < old.n;''', (gauge, )).fetchone()[0]
                    result['columns'][column] = int(missing)
                    report['missing'] += int(missing)
                report['tables'][legacy_table] = result
            report['ok'] = migrated and bool(tables) and report['missing'] == 0
            return report
        finally:
            if own_cursor:
                self.legacy_pressure_cursor = None
                cursor.close()

    def interruptLegacyPressure(self):
        """Stops a running <checkLegacyPressure> or <deleteLegacyPressure> from another thread, a delete is rolled back"""

        cursor = self.legacy_pressure_cursor
        if cursor is not None:
            cursor.interrupt()

    def deleteLegacyPressure(self) -> dict:
        """
        Deletes the old pressure tables after checking them again (<checkLegacyPressure>) in the same transaction:
        if a single reading is missing in the table with all gauges, nothing is deleted. The labels are kept.
        The file does not get smaller (DuckDB reuses the free space), a backup is a compact copy.

        :returns: report of the check
        :raises RuntimeError: if the check fails (nothing is deleted)
        """

        cursor = self.connection.cursor()
        self.legacy_pressure_cursor = cursor
        cursor.execute('BEGIN TRANSACTION;')
        try:
            report = self.checkLegacyPressure(cursor)
            if not report['ok']:
                raise RuntimeError(self.legacyPressureProblem(report))
            for legacy_table in report['tables']:
                cursor.execute(f'''DROP TABLE "{legacy_table}";''')
            text = ', '.join(f'{name} ({info["rows"]} rows)' for name, info in report['tables'].items())
            cursor.execute(
                f'''INSERT INTO {self.info_table.name} (Name, Value) VALUES (?, ?);''',
                (self.legacy_pressure_deleted_name, f'{GlobalConf.version}: {text}')
            )
            cursor.execute('COMMIT;')
        except Exception:
            try:
                cursor.execute('ROLLBACK;')
            except DuckDBError:
                pass
            raise
        finally:
            self.legacy_pressure_cursor = None
            cursor.close()

        GlobalConf.logger.info(f'DB: Old pressure tables deleted after the check: {text}')
        self.insertEvent('Database', 'legacy_pressure_deleted', f'Old pressure tables deleted after checking that all readings are in "{self.pressure_table.name}": {text}')
        return report

    @staticmethod
    def legacyPressureProblem(report: dict) -> str:
        """Why the old pressure tables must not be deleted (empty if they can)"""

        if not report['tables']:
            return 'There are no old pressure tables.'
        if not report['migrated']:
            return 'The old pressure data was not moved to the new table yet (no migration entry in the database).'
        if report['missing']:
            missing_columns = []
            for table, info in report['tables'].items():
                for column, missing in info['columns'].items():
                    if missing:
                        missing_columns.append(f'{table}.{column}: {missing}')
            columns = ', '.join(missing_columns)
            return f'{report["missing"]} readings of the old tables are not in the new table ({columns}).'
        return ''

    def updateColumns(self):
        """Updates all columns of all tables. WARNING: will delete old columns that are not used"""
        self.removeOldColumns()
        self.addNewColumns()

    def addNewColumns(self, table: Tables | None = None, columns: list[str] | None = None):
        """
        Add new columns to table (from structure-definition to database.db file)

        :param table: table where new columns should be added
        :param columns: list of columns to be added (when non are provided all new ones will be added)
        """

        tables = self.tables
        if table:
            tables = [table]

        for table in tables:
            old_columns = [res[1] for res in self._executeReturn(table.columns())]
            new_columns = table.columnNames()
            if columns:
                new_columns = [c for c in new_columns if c in columns]
            diff_columns = list(set(new_columns) - set(old_columns))
            if diff_columns:
                self._execute(table.alterAdd(diff_columns))

    def removeOldColumns(self, table: Tables | None = None, columns: list[str] | None = None):
        """
        Remove columns from table (from structure-definition to database.db file)

        :param table: table where columns should be removed
        :param columns: list of columns that are not removed
                        (when none are provided all columns that are not in the structure-definition will be removed)
        """

        tables = self.tables
        if table:
            tables = [table]

        for table in tables:
            old_columns = [res[1] for res in self._executeReturn(table.columns())]
            new_columns = table.columnNames()
            if columns:
                new_columns = [c for c in new_columns if c not in columns]
            diff_columns = list(set(old_columns) - set(new_columns))
            if diff_columns:
                self._execute(table.alterRemove(diff_columns))

    def getData(
        self,
        table_idx: int,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        bucket_seconds: int | None = None,
        envelope: bool = False
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get values from table with table_idx

        :param columns: column ids or column names
        :param table_idx: index of table
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param bucket_seconds: average data in time buckets of this size (None or <= 1: raw data)
        :param envelope: with buckets, also return min and max of every bucket (columns: avg, min, max)
        """

        columns_all = list(self.tables[table_idx].structure.keys())

        column_ids = columns
        if columns is None:
            column_ids = tuple(range(len(columns_all)))
        elif isinstance(columns, int):
            column_ids = (columns, )
        elif isinstance(columns, list):
            column_ids = []
            for column in columns:
                if column not in columns_all:
                    raise ValueError(f'Column "{column}" is not in table {self.tables[table_idx].name}')
                column_ids.append(columns_all.index(column))
            column_ids = tuple(column_ids)

        column_names, query = self.tables[table_idx].get(column_ids, start_time, end_time, bucket_seconds, envelope)
        results = self._executeReturn(query)
        if not results:
            return False
        return column_names, np.array(results)

    def insertPressure(self, pressures: dict[str, float | None]):
        """
        Inserts the pressure values of gauges, one row per gauge

        :param pressures: dictionary of {id of gauge: pressure in [mbar]}, None is stored as NULL (no reading)
        """

        if not pressures:
            return

        parameters = []
        for gauge, pressure in pressures.items():
            parameters += [gauge, pressure if pressure is not None and isfinite(pressure) else None]
        placeholders = ', '.join(['(?, ?)'] * len(pressures))
        query = f'''INSERT INTO {self.pressure_table.name} (Gauge, Pressure) VALUES {placeholders};'''
        self._executeParameterized(query, parameters)

    def getPressure(
        self,
        gauge: str,
        start_time: int | None = None,
        end_time: int | None = None,
        bucket_seconds: int | None = None,
        envelope: bool = False
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get pressure values of a gauge

        :param gauge: id of gauge
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param bucket_seconds: average data in time buckets of this size (None or <= 1: raw data)
        :param envelope: with buckets, also return min and max of every bucket (3 value columns: avg, min, max)

        :returns: tuple of column names and column values (with the time in the first column)
        """

        gauge_sql = gauge.replace("'", "''")
        column_names = self.pressure_table.columnNames()
        column_ids = (column_names.index('Time'), column_names.index('Pressure'))
        where = f"Gauge = '{gauge_sql}'"
        names, query = self.pressure_table.get(column_ids, start_time, end_time, bucket_seconds, envelope, where)
        results = self._executeReturn(query)
        if not results:
            return False
        return names, np.array(results)

    def insertPSU(
        self,
        ch0v: float,
        ch0i: float,
        ch1v: float,
        ch1i: float,
        ch2v: float,
        ch2i: float,
        ch3v: float,
        ch3i: float,
    ):
        """
        Inserts PSU values

        :param ch0v: measured voltage of channel 0 in [V]
        :param ch0i: measured current of channel 0 in [A]
        :param ch1v: measured voltage of channel 1 in [V]
        :param ch1i: measured current of channel 1 in [A]
        :param ch2v: measured voltage of channel 2 in [V]
        :param ch2i: measured current of channel 2 in [A]
        :param ch3v: measured voltage of channel 3 in [V]
        :param ch3i: measured current of channel 3 in [A]
        """

        self._execute(self.psu_table.insert(ch0v, ch0i, ch1v, ch1i, ch2v, ch2i, ch3v, ch3i))

    def getPSU(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get PSU values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp

        :returns: tuple of column names and column values
        """

        return self.getData(self.tables.index(self.psu_table), columns, start_time, end_time)

    def insertLaser(
        self,
        s: bool | int = -1,
        pc: bool | int = -1,
        l: int = -1,
        cht: float = -1,
        chst: float = -1,
        bt: float = -1,
        chf: float = -1,
        chp: float = -1,
        mrr: float | None = -1,
        pw: int = -1,
        rrd: int | None = -1,
        sb: int | None = -1,
        rl: float = -1
    ):
        """
        Inserts Laser values

        :param s: shutter on
        :param pc: pulsing on
        :param l: system status
        :param cht: chiller temperature in [°C]
        :param chst: chiller set temperature in [°C]
        :param bt: baseplate temperature in [°C]
        :param chf: chiller flowrate in [lpm]
        :param chp: chiller pressure (?CHP, most likely psi)
        :param mrr: amplifier repetition rate in [kHz] (None: unknown, stored as NULL)
        :param pw: pulse width in [fs]
        :param rrd: repetition rate divisor (None: unknown)
        :param sb: number of seeder bursts (None: unknown)
        :param rl: RF level in [%]
        """

        self._execute(self.laser_table.insert(int(s), int(pc), l, cht, chst, bt, chf, chp, mrr, pw, rrd, sb, rl))

    def getLaser(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get Laser values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp

        :returns: tuple of column names and column values
        """

        return self.getData(self.tables.index(self.laser_table), columns, start_time, end_time)

    def insertPowerMeter(
        self,
        power: float,
        power_dbm: float,
        current: float,
        irradiance: float,
        beam_diameter: float,
        attenuation: float,
        averaging: int,
        wavelength: int
    ):
        """
        Inserts Power Meter values

        :param power: power in [W]
        :param power_dbm: power in [dBm]
        :param current: current in [A]
        :param irradiance: irradiance in [W/cm²]
        :param beam_diameter: beam diameter in [mm]
        :param attenuation: attenuation in [dBm]
        :param averaging: count of averaging events
        :param wavelength: wavelength in [nm]
        """

        self._execute(self.power_meter_table.insert(
            power,
            power_dbm,
            current,
            irradiance,
            beam_diameter,
            attenuation,
            averaging,
            wavelength
        ))

    def getPowerMeter(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get Power Meter values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp

        :returns: tuple of column names and column values
        """

        return self.getData(self.tables.index(self.power_meter_table), columns, start_time, end_time)

    def insertEBIS(
        self,
        CatV: float,
        CatI: float,
        DT1V: float,
        DT1I: float,
        DT2V: float,
        DT2I: float,
        DT3V: float,
        DT3I: float,
        RepV: float,
        RepI: float,
        HeatV: float,
        HeatI: float
    ):
        """
        Inserts EBIS values

        :param CatV: cathode voltage in [V]
        :param CatI: cathode current in [A]
        :param DT1V: drift tube 1 voltage in [V]
        :param DT1I: drift tube 1 current in [A]
        :param DT2V: drift tube 2 voltage in [V]
        :param DT2I: drift tube 2 current in [A]
        :param DT3V: drift tube 3 voltage in [V]
        :param DT3I: drift tube 3 current in [A]
        :param RepV: repeller voltage in [V]
        :param RepI: repeller current in [A]
        :param HeatV: heating voltage in [V]
        :param HeatI: heating current in [A]
        """

        self._execute(self.ebis_table.insert(CatV, CatI, DT1V, DT1I, DT2V, DT2I, DT3V, DT3I, RepV, RepI, HeatV, HeatI))

    def getEBIS(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get EBIS values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp

        :returns: tuple of column names and column values
        """

        return self.getData(self.tables.index(self.ebis_table), columns, start_time, end_time)

    def insertElectrometer(self, current: float, zero_check: bool = False):
        """
        Inserts electrometer values

        :param current: current in [A] (the reading with zero check on, stored as Zero_Check_Current)
        :param zero_check: zero check was on (input shunted): the reading is not the input current
        """

        if zero_check:
            self._execute(self.electrometer_table.insert(None, 1, current))
        else:
            self._execute(self.electrometer_table.insert(current, 0, None))

    def getElectrometer(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get electrometer values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        """

        return self.getData(self.tables.index(self.electrometer_table), columns, start_time, end_time)

    def insertDelayStage(self, delay: float):
        """
        Inserts delay stage values

        :param delay: delay relative to the zero time in [ps]
        """

        self._execute(self.delay_stage_table.insert(delay))

    def getDelayStage(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get delay stage values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        """

        return self.getData(self.tables.index(self.delay_stage_table), columns, start_time, end_time)

    def insertCamera(
        self,
        x: float | None,
        y: float | None,
        fwhm_x: float | None,
        fwhm_y: float | None,
        maximum: float,
        saturation: float,
        scale: float | None = None
    ):
        """
        Inserts the beam on the camera

        :param x: centroid x in [px] (None: no beam)
        :param y: centroid y in [px] (None: no beam)
        :param fwhm_x: FWHM in x in [px] (None: no beam)
        :param fwhm_y: FWHM in y in [px] (None: no beam)
        :param maximum: maximum pixel value
        :param saturation: saturated pixels in [%]
        :param scale: scale of the image in [µm/px] for the values in µm (None: no scale, stored as NULL)
        """

        values = [x, y, fwhm_x, fwhm_y]
        micrometers = [value * scale if scale and value is not None else None for value in values]
        self._execute(self.camera_table.insert(*values, maximum, saturation, *micrometers))

    def getCamera(
        self,
        columns: int | tuple[int] | list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None
    ) -> bool | tuple[list, np.ndarray]:
        """
        Get camera values

        :param columns: list of name of columns, tuple of ids of columns or None(=all columns)
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        """

        return self.getData(self.tables.index(self.camera_table), columns, start_time, end_time)

    def insertEvent(
        self,
        source: str,
        event_type: str,
        message: str = '',
        value: float = 0.,
        force_commit: bool = True
    ):
        """
        Inserts an event (committed immediately by default, so it is not lost on a crash)

        :param source: source of event (e.g. "EBIS", "PSU", "Pressure")
        :param event_type: type of event (e.g. "interlock_hard", "connection_lost")
        :param message: human readable message
        :param value: optional value (e.g. pressure at the time of the trip)
        :param force_commit: commit immediately
        """

        try:
            self._executeParameterized(
                self.events_table.insertParameterized(),
                (str(source), str(event_type), str(message), float(value)),
                force_commit=force_commit
            )
        except Exception as error:
            # logging an event must never crash the caller (e.g. the interlock)
            GlobalConf.logger.error(f'DB: Could not insert event ({source}, {event_type}, {message}, {value}): {error}')

    def getEvents(
        self,
        start_time: int | None = None,
        end_time: int | None = None,
        source: str | None = None
    ) -> list[tuple[int, str, str, str, float]]:
        """
        Get events within given timeframe

        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param source: only events of this source (None = all)
        :returns: list of (time, source, type, message, value)
        """

        if not self.isOpen():
            return []

        conditions = []
        parameters = []
        if start_time is not None:
            conditions.append('Time >= ?')
            parameters.append(int(start_time))
        if end_time is not None:
            conditions.append('Time <= ?')
            parameters.append(int(end_time))
        if source is not None:
            conditions.append('Source = ?')
            parameters.append(source)
        condition = f' WHERE {" AND ".join(conditions)}' if conditions else ''

        query = f'''SELECT Time, Source, Type, Message, Value FROM {self.events_table.name}{condition} ORDER BY Time, rowid;'''
        try:
            self.cursor.execute(query, parameters)
            return self.cursor.fetchall()
        except Exception as error:
            GlobalConf.logger.error(f'DB: Could not read events: {error}')
            return []

    def getLabels(self, table_name: str) -> dict[str, tuple[str, str]]:
        """
        Returns the latest labels of the columns of a table

        :param table_name: name of the data table
        :returns: dictionary of {column_name: (label, unit)}
        """

        if table_name in self.labels_cache:
            return dict(self.labels_cache[table_name])

        labels = {}
        if self.connection is None or self.cursor is None:
            return labels

        try:
            self.cursor.execute(
                f'''SELECT ColumnName, Label, Unit FROM {self.labels_table.name} WHERE TableName = ? ORDER BY Time, rowid;''',
                (table_name, )
            )
            for column_name, label, unit in self.cursor.fetchall():
                labels[column_name] = (label, unit)
        except Exception as error:
            GlobalConf.logger.error(f'DB: Could not read labels of table "{table_name}": {error}')

        self.labels_cache[table_name] = labels
        return dict(labels)

    def getLabelHistory(self, table_name: str, column_name: str) -> list[tuple[int, str, str]]:
        """
        Returns all labels a column ever had

        :param table_name: name of the data table
        :param column_name: name of the column
        :returns: list of (time, label, unit)
        """

        if self.connection is None or self.cursor is None:
            return []

        try:
            self.cursor.execute(
                f'''SELECT Time, Label, Unit FROM {self.labels_table.name} WHERE TableName = ? AND ColumnName = ? ORDER BY Time, rowid;''',
                (table_name, column_name)
            )
            return self.cursor.fetchall()
        except Exception as error:
            GlobalConf.logger.error(f'DB: Could not read label history of "{table_name}.{column_name}": {error}')
            return []

    def getNamePeriods(self, table_name: str) -> dict[str, list[tuple[str, str, int, int | None]]]:
        """
        Returns when which name was used: every label of a column is valid until the next label of this column.
        Empty labels (readings without a name) are not returned.

        :param table_name: name of the data table
        :returns: dictionary of {name: [(column_name, unit, start_time, end_time or None if still valid), ...]},
                  latest name first
        """

        if self.connection is None or self.cursor is None:
            return {}

        query = f'''
            SELECT ColumnName, Time, Label, Unit FROM {self.labels_table.name}
            WHERE TableName = ? ORDER BY ColumnName, Time, rowid;
        '''
        try:
            self.cursor.execute(query, (table_name, ))
            rows = self.cursor.fetchall()
        except Exception as error:
            GlobalConf.logger.error(f'DB: Could not read names of table "{table_name}": {error}')
            return {}

        periods = []
        for row, next_row in zip(rows, rows[1:] + [None]):
            column_name, start_time, label, unit = row
            end_time = next_row[1] if next_row is not None and next_row[0] == column_name else None
            if label:
                periods.append((label, (column_name, unit, start_time, end_time)))

        # names that are still used first, then the most recently used ones
        periods.sort(key=lambda period: (period[1][3] is None, period[1][3] or 0, period[1][2]), reverse=True)
        names = {}
        for label, period in periods:
            names.setdefault(label, []).append(period)
        for name_periods in names.values():
            name_periods.sort(key=lambda period: period[2])
        return names

    def setLabelHistory(self, table_name: str, column_name: str, history: list[tuple[int, str, str]]) -> bool:
        """
        Replaces all labels of a column (e.g. to assign the readings of a time to a different name), the readings stay

        :param table_name: name of the data table
        :param column_name: name of the column
        :param history: list of (time, label, unit), an empty label means that the readings of this time have no name
        :returns: True if the labels were stored
        """

        old_history = self.getLabelHistory(table_name, column_name)
        GlobalConf.logger.info(f'DB: Labels of "{table_name}.{column_name}" changed from {old_history} to {history}')
        insert = f'''INSERT INTO {self.labels_table.name} (Time, TableName, ColumnName, Label, Unit) VALUES (?, ?, ?, ?, ?);'''
        delete = f'''DELETE FROM {self.labels_table.name} WHERE TableName = ? AND ColumnName = ?;'''
        stored = True
        try:
            self._executeParameterized(delete, (table_name, column_name))
            for time, label, unit in history:
                self._executeParameterized(insert, (time, table_name, column_name, label, unit))
        except Exception as error:
            GlobalConf.logger.error(f'DB: Could not store labels of "{table_name}.{column_name}", restoring the old ones: {error}')
            stored = False
            self._executeParameterized(delete, (table_name, column_name))
            for time, label, unit in old_history:
                self._executeParameterized(insert, (time, table_name, column_name, label, unit))

        self.labels_cache.pop(table_name, None)
        self._commit()
        return stored

    def updateLabels(self, table_name: str, labels: dict[str, str | tuple[str, str]]):
        """
        Stores the labels of the columns of a table, but only if they changed (rename-proof logging)

        :param table_name: name of the data table
        :param labels: dictionary of {column_name: label} or {column_name: (label, unit)}
        """

        tables = {table.name: table for table in self.tables}
        if table_name not in tables:
            GlobalConf.logger.error(f'DB: Can not set labels, table "{table_name}" does not exist')
            return

        old_labels = self.getLabels(table_name)
        changed = False
        for column_name, label in labels.items():
            # tables with names: the "column" is an id of a row (e.g. of a pressure gauge), so all are valid
            if not tables[table_name].track_names and column_name not in tables[table_name].structure:
                GlobalConf.logger.error(f'DB: Can not set label "{label}", column "{column_name}" does not exist in table "{table_name}"')
                continue

            unit = ''
            if isinstance(label, (tuple, list)):
                label, unit = label

            if old_labels.get(column_name) == (label, unit):
                continue

            if column_name in old_labels:
                GlobalConf.logger.info(f'DB: Label of "{table_name}.{column_name}" changed from "{old_labels[column_name][0]}" to "{label}"')
                # a renamed label is valid from now on
                query = self.labels_table.insertParameterized()
                parameters = (table_name, column_name, str(label), str(unit))
            else:
                # the first label is valid from time 0, so it also describes all old data
                query = f'''INSERT INTO {self.labels_table.name} (Time, TableName, ColumnName, Label, Unit) VALUES (?, ?, ?, ?, ?);'''
                parameters = (0, table_name, column_name, str(label), str(unit))
            try:
                self._executeParameterized(query, parameters)
                changed = True
            except Exception as error:
                GlobalConf.logger.error(f'DB: Could not store label "{label}" of "{table_name}.{column_name}": {error}')

        if changed:
            self.labels_cache.pop(table_name, None)
            self._commit()

    def getSize(self) -> int:
        """Returns the size of the database files (including the write-ahead log) in bytes"""

        size = 0
        for path in [self.database_path, self.database_path.with_name(self.database_path.name + '.wal')]:
            try:
                size += path.stat().st_size
            except OSError:
                pass
        return size

    def close(self):
        """Must be called on close"""

        if not self.isOpen():
            return

        self.connection.commit()
        # writes a checkpoint, DuckDB >= 2.0 reports open objects at exit as leaks otherwise
        self.cursor.close()
        self.connection.close()
        self.cursor = None
        self.connection = None
        self.closed = True


def main():
    """Reads and plots the pressures of some gauges (only reads, the GUI must be closed)"""

    # only for this test (the GUI does not need matplotlib)
    import matplotlib.pyplot as plt

    logging.basicConfig(level=logging.DEBUG)

    db = DB(debug=True)

    start_time = time()
    gauges = ['ADC 1', 'ADC 2', 'ADC 4']
    pressures = {gauge: db.getPressure(gauge) for gauge in gauges}
    print(f'getPressure(): took {time() - start_time:.2f} seconds')

    if any(pressure is not False for pressure in pressures.values()):
        for gauge, pressure in pressures.items():
            if pressure is not False:
                values = pressure[1].astype(float)
                plt.plot(values[:, 0], values[:, 1], label=gauge)
        plt.legend(loc='upper right')
        plt.yscale('log')
        plt.show()

    db.close()


def testData():
    """WRITES into the database: random power meter values for 30 minutes"""

    db = DB(debug=True)

    for i in range(1800):
        print(f'{i} seconds')

        power = (7.5 + random() * 0.5) * 1E-3
        power_dbm = 10 * log10(1000 * power)
        current = (2 + random() * 0.5) * 1E-7
        beam_diameter = 2.2
        attenuation = 0
        averaging = 10
        wavelength = 276
        beam_area = (beam_diameter / sqrt(2) / 10) ** 2 / 4 * pi
        irradiance = power / beam_area

        db.insertPowerMeter(power, power_dbm, current, irradiance, beam_diameter, attenuation, averaging, wavelength)

        sleep(1)

    db.close()


def renameColumns():
    """CHANGES the database: renames columns of a table"""

    db = DB(debug=True, no_setup=True)

    '''
    name = 'PSU'
    structure = {
        'CH0V': 'Channel0_Voltage',
        'CH0I': 'Channel0_Current',
        'CH1V': 'Channel1_Voltage',
        'CH1I': 'Channel1_Current',
        'CH2V': 'Channel2_Voltage',
        'CH2I': 'Channel2_Current',
        'CH3V': 'Channel3_Voltage',
        'CH3I': 'Channel3_Current',
    }
    '''

    '''
    name = 'Laser'
    structure = {
        'S': 'Shutter',
        'PC': 'Pulsing',
        'L': 'Status',
        'CHT': 'Chiller_Temperature',
        'CHST': 'Chiller_Set_Temperature',
        'BT': 'Baseplate_Temperature',
        'CHF': 'Chiller_Flow',
        'MRR': 'Amplifier_Repetition_Rate',
        'PW': 'Pulse_Width',
        'RRD': 'Repetition_Rate_Divisor',
        'SB': 'Seeder_Bursts',
        'RL': 'RF_Level',
    }
    '''

    name = 'PowerMeter'
    structure = {
        'Beam_diameter': 'Beam_Diameter',
    }

    for old, new in structure.items():
        db._execute(f'ALTER TABLE {name} RENAME COLUMN {old} to {new};')

    db.close()


def queryPlan():
    """Prints the query plan and the time column of the laser table"""

    db = DB(debug=True)

    print(db._executeReturn('''
        EXPLAIN QUERY PLAN
        SELECT * FROM Laser WHERE Time >= 1700000000 AND Time <= 1700003600;
    '''))

    print(db._executeReturn('PRAGMA table_info(Laser);'))

    print(db._executeReturn('SELECT typeof(Time), Time FROM Laser LIMIT 20;'))

    print(db._executeReturn('SELECT typeof(Time), COUNT(*) FROM Laser GROUP BY typeof(Time);'))

    db.close()


def timeDB():
    """Measures how long reading a month and eight months of laser data takes"""

    db = DB()
    # db = DB(debug=True, db_type=DB.DBType.SQLITE3, db_file='Laserlab_backup.db')

    start_time = time()
    db.getLaser(
        start_time=int(datetime.strptime('01.08.2025 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp()),
        end_time=int(datetime.strptime('31.08.2025 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp())
    )
    print(f'Took {time() - start_time}s to look up data from 01.08.2025 to 31.08.2025')

    start_time = time()
    db.getLaser(
        start_time=int(datetime.strptime('01.01.2025 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp()),
        end_time=int(datetime.strptime('31.08.2025 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp())
    )
    print(f'Took {time() - start_time}s to look up data from 01.01.2025 to 31.08.2025')

    db.close()

    # results:
    # sqlite3 (indexed): 4.68 s (August), 63.1 s (January to August)
    # sqlite3 (pragmas): 4.63 s (August), 64.0 s (January to August)
    # duckdb: 3.17 s (August), 45.7 s (January to August)


def setupDuckdbNaive():
    """WRITES into the database: copies the data of the old sqlite3 database row by row"""

    db_sqlite3 = DB(debug=True, no_setup=True, db_file='Laserlab.db', db_type=DB.DBType.SQLITE3)
    db_duckdb = DB(debug=True, db_type=DB.DBType.DUCKDB)

    # the pressures have a different structure now, use setupDuckdb() for them
    for device in ['PSU', 'Laser', 'PowerMeter', 'EBIS']:
        print(f'Working on migrating "{device}"')
        print(' .reading data')
        data = db_sqlite3.__getattribute__(f'get{device}')(
            start_time=int(datetime.strptime('01.01.2000 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp()),
            end_time=int(datetime.strptime('01.01.2030 00:00:00', '%d.%m.%Y %H:%M:%S').timestamp())
        )

        print(' .writing data')
        for d in data:
            db_duckdb.__getattribute__(f'insert{device}')(*d[1:])

        print(' .done')

    db_sqlite3.close()
    db_duckdb.close()


def setupDuckdb():
    """WRITES into the database: copies the tables of the old sqlite3 database"""

    db_duckdb = DB(debug=True, db_type=DB.DBType.DUCKDB)

    db_duckdb._execute('INSTALL sqlite;')
    db_duckdb._execute('LOAD sqlite;')

    sqlite_path = Path(__file__).parents[1] / DefaultParams.db_folder / 'Laserlab_backup.db'
    db_duckdb._execute(f'''ATTACH '{sqlite_path}' AS sqlite_db (TYPE SQLITE);''')

    # copied to the old pressure table, it is moved to the table with all gauges at the next start
    db_duckdb._execute('''CREATE TABLE IF NOT EXISTS Pressure (Time BIGINT, PITBUL FLOAT, LSD FLOAT, ESD FLOAT, Prevac FLOAT);''')

    for table in ['Pressure', 'PSU', 'Laser', 'PowerMeter', 'EBIS']:
        print(f'Copying table {table} ...')
        db_duckdb._execute(f'''INSERT INTO {table} SELECT * FROM sqlite_db.{table}''')

    db_duckdb.close()


if __name__ == '__main__':
    main()
