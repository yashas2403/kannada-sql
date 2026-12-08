"""
Schema Analyzer Module
Analyzes PostgreSQL database schema to understand structure and relationships
"""

import psycopg2
from typing import Dict, List, Optional
from psycopg2.extras import RealDictCursor


class SchemaAnalyzer:
    """
    Analyzes PostgreSQL database schema
    Extracts table information, columns, data types, and relationships
    """
    
    def __init__(
        self, 
        host: str, 
        port: str, 
        database: str, 
        user: str, 
        password: str
    ):
        """
        Initialize the schema analyzer
        
        Args:
            host (str): Database host
            port (str): Database port
            database (str): Database name
            user (str): Database user
            password (str): Database password
        """
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
        self.connection = None
        self.schema_cache = None
    
    def connect(self) -> None:
        """Establish database connection"""
        try:
            self.connection = psycopg2.connect(
                host=self.host,
                port=self.port,
                database=self.database,
                user=self.user,
                password=self.password
            )
            print(f"✓ Connected to PostgreSQL database: {self.database}")
        except Exception as e:
            print(f"✗ Failed to connect to PostgreSQL: {e}")
            raise
    
    def disconnect(self) -> None:
        """Close database connection"""
        if self.connection:
            self.connection.close()
            self.connection = None
            print("✓ Disconnected from PostgreSQL")
    
    INTERNAL_TABLES = {
        'tenants', 'roles', 'permissions', 'role_permissions',
        'users', 'user_roles', 'refresh_tokens', 'audit_log', 'audit_logs',
        'sessions', 'system_settings', '_migrations',
    }

    def get_tables(self, include_internal: bool = False) -> List[str]:
        """
        Get list of all tables in the database.

        Args:
            include_internal (bool): If False, exclude auth/RBAC/migration tables.

        Returns:
            List[str]: List of table names
        """
        if not self.connection:
            self.connect()
        
        query = """
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'public' 
            AND table_type = 'BASE TABLE'
            ORDER BY table_name;
        """
        
        with self.connection.cursor() as cursor:
            cursor.execute(query)
            tables = [row[0] for row in cursor.fetchall()]

        if not include_internal:
            tables = [t for t in tables if t.lower() not in self.INTERNAL_TABLES]

        return tables
    
    def get_table_columns(self, table_name: str) -> List[Dict]:
        """
        Get column information for a specific table
        
        Args:
            table_name (str): Name of the table
            
        Returns:
            List[Dict]: List of column information
        """
        if not self.connection:
            self.connect()
        
        query = """
            SELECT 
                column_name,
                data_type,
                is_nullable,
                column_default
            FROM information_schema.columns
            WHERE table_schema = 'public' 
            AND table_name = %s
            ORDER BY ordinal_position;
        """
        
        with self.connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query, (table_name,))
            columns = cursor.fetchall()
        
        return [dict(col) for col in columns]
    
    def get_primary_keys(self, table_name: str) -> List[str]:
        """
        Get primary key columns for a table
        
        Args:
            table_name (str): Name of the table
            
        Returns:
            List[str]: List of primary key column names
        """
        if not self.connection:
            self.connect()
        
        query = """
            SELECT a.attname
            FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid
                AND a.attnum = ANY(i.indkey)
            WHERE i.indrelid = %s::regclass
            AND i.indisprimary;
        """
        
        with self.connection.cursor() as cursor:
            cursor.execute(query, (table_name,))
            pk_columns = [row[0] for row in cursor.fetchall()]
        
        return pk_columns
    
    def get_foreign_keys(self) -> List[Dict]:
        """
        Get all foreign key relationships in the database
        
        Returns:
            List[Dict]: List of foreign key relationships
        """
        if not self.connection:
            self.connect()
        
        query = """
            SELECT
                tc.table_name AS from_table,
                kcu.column_name AS from_column,
                ccu.table_name AS to_table,
                ccu.column_name AS to_column
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_schema = 'public';
        """
        
        with self.connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query)
            foreign_keys = cursor.fetchall()
        
        return [dict(fk) for fk in foreign_keys]
    
    def get_schema_info(self) -> Dict:
        """
        Get complete schema information
        
        Returns:
            Dict: Complete database schema information
        """
        if self.schema_cache:
            return self.schema_cache
        
        if not self.connection:
            self.connect()
        
        tables = self.get_tables()
        schema_info = {
            'database': self.database,
            'tables': {},
            'relationships': self.get_foreign_keys()
        }
        
        for table in tables:
            columns = self.get_table_columns(table)
            primary_keys = self.get_primary_keys(table)
            
            schema_info['tables'][table] = {
                'columns': columns,
                'primary_keys': primary_keys
            }
        
        self.schema_cache = schema_info
        return schema_info
    
    def _get_enum_or_sample_values(self, table_name: str, column_name: str, data_type: str) -> List[str]:
        """Return distinct sample/enum values for low-cardinality categorical or enum columns."""
        if not self.connection:
            self.connect()
        try:
            with self.connection.cursor() as cursor:
                if data_type == 'USER-DEFINED':
                    cursor.execute(
                        f"SELECT DISTINCT {column_name}::text FROM {table_name} "
                        f"WHERE {column_name} IS NOT NULL ORDER BY 1 LIMIT 10;"
                    )
                    return [str(r[0]).strip() for r in cursor.fetchall()]

                # Only inspect small categorical / boolean / status / flag columns
                col_lower = column_name.lower()
                if data_type == 'boolean' or any(
                    hint in col_lower for hint in ('rating', 'status', 'type', 'category', 'active', 'name')
                ):
                    cursor.execute(
                        f"SELECT DISTINCT {column_name}::text FROM {table_name} "
                        f"WHERE {column_name} IS NOT NULL LIMIT 13;"
                    )
                    vals = [str(r[0]).strip() for r in cursor.fetchall()]
                    if 0 < len(vals) <= 12:
                        return sorted(vals)
        except Exception:
            if self.connection:
                self.connection.rollback()
        return []

    def generate_schema_description(self, include_samples: bool = True, ddl_format: bool = True) -> str:
        """
        Generate database schema description for LLM consumption.

        Args:
            include_samples (bool): Include distinct sample values for categorical/enum columns.
            ddl_format (bool): Format tables as CREATE TABLE DDL (preferred by code LLMs).

        Returns:
            str: Schema description string
        """
        schema_info = self.get_schema_info()

        fk_by_table: Dict[str, List[Dict]] = {}
        for fk in schema_info['relationships']:
            fk_by_table.setdefault(fk['from_table'], []).append(fk)

        if ddl_format:
            parts = [f"-- PostgreSQL Database: {schema_info['database']} ({len(schema_info['tables'])} tables)\n"]
            for table_name, table_info in schema_info['tables'].items():
                col_lines = []
                for col in table_info['columns']:
                    col_name = col['column_name']
                    dtype = col['data_type']
                    null_str = "" if col['is_nullable'] == 'YES' else " NOT NULL"
                    comment = ""
                    if include_samples:
                        samples = self._get_enum_or_sample_values(table_name, col_name, dtype)
                        if samples:
                            quoted = ", ".join(repr(s) for s in samples[:8])
                            suffix = ", ..." if len(samples) > 8 else ""
                            comment = f"  -- values: {quoted}{suffix}"
                    col_lines.append(f"    {col_name} {dtype}{null_str},{comment}")

                if table_info['primary_keys']:
                    pk_str = ', '.join(table_info['primary_keys'])
                    col_lines.append(f"    PRIMARY KEY ({pk_str}),")
                for fk in fk_by_table.get(table_name, []):
                    col_lines.append(
                        f"    FOREIGN KEY ({fk['from_column']}) REFERENCES {fk['to_table']}({fk['to_column']}),"
                    )

                # Strip trailing comma on last constraint/column line
                if col_lines:
                    last = col_lines[-1]
                    if ',' in last:
                        idx = last.rfind(',')
                        col_lines[-1] = last[:idx] + last[idx + 1:]

                parts.append(f"CREATE TABLE {table_name} (\n" + "\n".join(col_lines) + "\n);\n")

            if schema_info['relationships']:
                parts.append("-- Foreign Key Join Paths (exact columns to use in JOIN ON):")
                for fk in schema_info['relationships']:
                    parts.append(
                        f"--   {fk['from_table']}.{fk['from_column']} = {fk['to_table']}.{fk['to_column']}"
                    )
                parts.append("")
            return "\n".join(parts)

        description_parts = [
            f"Database: {schema_info['database']}",
            f"\nTables ({len(schema_info['tables'])}):\n"
        ]

        # Describe each table
        for table_name, table_info in schema_info['tables'].items():
            description_parts.append(f"\n{table_name}:")

            # Primary keys
            if table_info['primary_keys']:
                pk_str = ', '.join(table_info['primary_keys'])
                description_parts.append(f"  Primary Key: {pk_str}")

            # Columns
            description_parts.append("  Columns:")
            for col in table_info['columns']:
                nullable = "NULL" if col['is_nullable'] == 'YES' else "NOT NULL"
                sample_hint = ""
                if include_samples:
                    samples = self._get_enum_or_sample_values(table_name, col['column_name'], col['data_type'])
                    if samples:
                        sample_hint = f" [values: {', '.join(repr(s) for s in samples[:8])}]"
                description_parts.append(
                    f"    - {col['column_name']} ({col['data_type']}, {nullable}){sample_hint}"
                )

        # Describe relationships
        if schema_info['relationships']:
            description_parts.append("\n\nRelationships (Foreign Keys):")
            for fk in schema_info['relationships']:
                description_parts.append(
                    f"  - {fk['from_table']}.{fk['from_column']} → "
                    f"{fk['to_table']}.{fk['to_column']}"
                )

        return '\n'.join(description_parts)
    
    def get_sample_data(self, table_name: str, limit: int = 3) -> List[Dict]:
        """
        Get sample rows from a table
        
        Args:
            table_name (str): Name of the table
            limit (int): Number of sample rows
            
        Returns:
            List[Dict]: Sample rows
        """
        if not self.connection:
            self.connect()
        
        query = f"SELECT * FROM {table_name} LIMIT %s;"
        
        with self.connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query, (limit,))
            rows = cursor.fetchall()
        
        return [dict(row) for row in rows]

    def get_foreign_keys_text(self) -> str:
        """Return a concise, structured Foreign Key join summary from live schema metadata."""
        schema_info = self.get_schema_info()
        rels = schema_info.get("relationships") or []
        if not rels:
            return "(no foreign keys)"
        return "\n".join(
            f"- {fk['from_table']}.{fk['from_column']} = {fk['to_table']}.{fk['to_column']}"
            for fk in rels
        )

    def diagnose_sql_error(self, failed_sql: str, pg_error: str) -> str:
        """
        Enrich a PostgreSQL execution error using structured schema metadata
        (without regex-parsing DDL strings) and strip misleading HINT lines.
        """
        import re

        clean_lines = [
            ln for ln in (pg_error or "").splitlines()
            if not ln.strip().upper().startswith("HINT:")
        ]
        diag = ["\n".join(clean_lines).strip()]

        m = re.search(
            r'column\s+([a-zA-Z_]\w*)\.([a-zA-Z_]\w*)\s+does not exist',
            pg_error or "",
            re.IGNORECASE,
        )
        if m:
            alias, bad_col = m.group(1).lower(), m.group(2).lower()
            alias_map: Dict[str, str] = {}
            for tbl, al in re.findall(
                r'\b(?:FROM|JOIN)\s+([a-zA-Z_]\w*)(?:\s+(?:AS\s+)?([a-zA-Z_]\w*))?',
                failed_sql or "",
                re.IGNORECASE,
            ):
                t_low = tbl.lower()
                a_low = (al or tbl).lower()
                if a_low not in ("on", "where", "group", "order", "limit", "join", "inner", "left", "right"):
                    alias_map[a_low] = t_low
                alias_map[t_low] = t_low

            schema_info = self.get_schema_info()
            tables_meta = {k.lower(): v for k, v in schema_info.get("tables", {}).items()}
            target_table = alias_map.get(alias)
            if target_table and target_table in tables_meta:
                cols = [c["column_name"] for c in tables_meta[target_table]["columns"]]
                diag.append(
                    f"SCHEMA FACT: Alias '{alias}' refers to table '{target_table}', "
                    f"which does NOT contain '{bad_col}'. "
                    f"Valid columns of '{target_table}': [{', '.join(cols)}]."
                )
                rels = [
                    f"{fk['from_table']}.{fk['from_column']} = {fk['to_table']}.{fk['to_column']}"
                    for fk in schema_info.get("relationships", [])
                    if fk["from_table"].lower() == target_table or fk["to_table"].lower() == target_table
                ]
                if rels:
                    diag.append(f"VALID FOREIGN KEYS FOR '{target_table}': {'; '.join(rels)}.")
        return "\n".join(diag)
