"""
Query Executor Module
Executes SQL queries safely and formats results
"""

import time
import psycopg2
from typing import Dict, List, Optional
from psycopg2.extras import RealDictCursor


class QueryExecutor:
    """
    Executes SQL queries safely with timeouts and row limits
    Formats results for display
    """
    
    def __init__(
        self,
        host: str,
        port: str,
        database: str,
        user: str,
        password: str,
        timeout: int = 30,
        max_rows: int = 1000
    ):
        """
        Initialize the query executor
        
        Args:
            host (str): Database host
            port (str): Database port
            database (str): Database name
            user (str): Database user
            password (str): Database password
            timeout (int): Query timeout in seconds
            max_rows (int): Maximum rows to return
        """
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
        self.timeout = timeout
        self.max_rows = max_rows
        self.connection = None
        self.query_stats = {
            'total_queries': 0,
            'successful_queries': 0,
            'failed_queries': 0,
            'total_execution_time': 0
        }
    
    def connect(self) -> None:
        """Establish database connection"""
        try:
            self.connection = psycopg2.connect(
                host=self.host,
                port=self.port,
                database=self.database,
                user=self.user,
                password=self.password,
                options=f'-c statement_timeout={self.timeout * 1000}'  # Convert to milliseconds
            )
            # Set to read-only mode for safety
            self.connection.set_session(readonly=True, autocommit=True)
            print(f"✓ Query executor connected to: {self.database}")
        except Exception as e:
            print(f"✗ Failed to connect: {e}")
            raise
    
    def disconnect(self) -> None:
        """Close database connection"""
        if self.connection:
            self.connection.close()
            self.connection = None
            print("✓ Query executor disconnected")
    
    def execute_query(self, sql: str) -> Dict:
        """
        Execute SQL query and return results
        
        Args:
            sql (str): SQL query to execute
            
        Returns:
            Dict: Query results with metadata
        """
        if not self.connection:
            self.connect()
        
        start_time = time.time()
        self.query_stats['total_queries'] += 1
        
        try:
            with self.connection.cursor(cursor_factory=RealDictCursor) as cursor:
                # Execute query
                cursor.execute(sql)
                
                # Fetch results (limited)
                rows = cursor.fetchmany(self.max_rows)
                
                # Get column names
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                
                # Calculate execution time
                execution_time = time.time() - start_time
                self.query_stats['total_execution_time'] += execution_time
                self.query_stats['successful_queries'] += 1
                
                # Check if there are more rows
                has_more = cursor.rowcount > self.max_rows if cursor.rowcount else False
                
                return {
                    'success': True,
                    'rows': [dict(row) for row in rows],
                    'columns': columns,
                    'row_count': len(rows),
                    'execution_time': round(execution_time, 3),
                    'has_more': has_more,
                    'max_rows': self.max_rows
                }
        
        except psycopg2.errors.QueryCanceled:
            self.query_stats['failed_queries'] += 1
            return {
                'success': False,
                'error': f'Query timeout: exceeded {self.timeout} seconds',
                'execution_time': self.timeout
            }
        
        except psycopg2.Error as e:
            self.query_stats['failed_queries'] += 1
            execution_time = time.time() - start_time
            return {
                'success': False,
                'error': f'Database error: {str(e)}',
                'execution_time': round(execution_time, 3)
            }
        
        except Exception as e:
            self.query_stats['failed_queries'] += 1
            execution_time = time.time() - start_time
            return {
                'success': False,
                'error': f'Execution error: {str(e)}',
                'execution_time': round(execution_time, 3)
            }
    
    def format_results(self, rows: List[Dict], columns: List[str]) -> Dict:
        """
        Format query results for display
        
        Args:
            rows (List[Dict]): Query result rows
            columns (List[str]): Column names
            
        Returns:
            Dict: Formatted results
        """
        if not rows:
            return {
                'formatted_rows': [],
                'column_info': [],
                'summary': 'No results found'
            }
        
        # Get column info with data types
        column_info = []
        for col in columns:
            sample_value = rows[0].get(col) if rows else None
            data_type = type(sample_value).__name__ if sample_value is not None else 'unknown'
            column_info.append({
                'name': col,
                'type': data_type
            })
        
        # Format rows (convert special types to strings)
        formatted_rows = []
        for row in rows:
            formatted_row = {}
            for col in columns:
                value = row.get(col)
                # Convert to string for JSON serialization
                if value is None:
                    formatted_row[col] = None
                elif isinstance(value, (int, float, str, bool)):
                    formatted_row[col] = value
                else:
                    formatted_row[col] = str(value)
            formatted_rows.append(formatted_row)
        
        return {
            'formatted_rows': formatted_rows,
            'column_info': column_info,
            'summary': f'{len(rows)} row(s) returned'
        }
    
    def get_query_stats(self) -> Dict:
        """
        Get query execution statistics
        
        Returns:
            Dict: Query statistics
        """
        avg_time = (
            self.query_stats['total_execution_time'] / self.query_stats['total_queries']
            if self.query_stats['total_queries'] > 0
            else 0
        )
        
        return {
            'total_queries': self.query_stats['total_queries'],
            'successful_queries': self.query_stats['successful_queries'],
            'failed_queries': self.query_stats['failed_queries'],
            'average_execution_time': round(avg_time, 3),
            'total_execution_time': round(self.query_stats['total_execution_time'], 3)
        }
    
    def reset_stats(self) -> None:
        """Reset query statistics"""
        self.query_stats = {
            'total_queries': 0,
            'successful_queries': 0,
            'failed_queries': 0,
            'total_execution_time': 0
        }
