"""
SQL Generator Module
Generates SQL queries from natural language using a LOCAL LLM via Ollama.
MAXIMUM SECURITY VERSION - Zero tolerance for data damage/leakage

Hardware target: NVIDIA RTX 4070 (24 GB VRAM) + 100 GB RAM
Recommended model: qwen2.5-coder:7b  (fits entirely in 24 GB VRAM, top-tier SQL accuracy)
Fallback model   : sqlcoder:7b        (SQL-specialist, slightly older)
"""

import re
import hashlib
import logging
import time
from typing import Dict, Optional, List, Set
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama

# Configure security audit logging
security_logger = logging.getLogger('sql_security')
security_logger.setLevel(logging.WARNING)
handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter('%(asctime)s - SECURITY - %(message)s'))
security_logger.addHandler(handler)


class SQLGenerator:
    """
    Generates SQL queries from natural language questions.
    Uses a LOCAL Ollama model — no cloud API calls, no data leaves the machine.
    """

    SENSITIVE_TABLES = {
        'users', 'user_roles', 'roles', 'permissions', 'role_permissions',
        'tenants', 'audit_logs', 'refresh_tokens', 'sessions', 'system_settings',
        'user', 'role', 'permission', 'tenant', 'audit_log', 'refresh_token', 'session'
    }

    # Explicit block list for non-admin questions
    BLOCKED_KEYWORDS_FOR_NON_ADMIN = {
        'user', 'users', 'role', 'roles', 'permission', 'permissions',
        'tenant', 'tenants', 'audit', 'login', 'password', 'credential', 'credentials',
        'session', 'sessions', 'secret', 'token', 'tokens', 'refresh_token',
        'authentication', 'authenticate', 'admin', 'superadmin', 'grant', 'revoke',
        'privilege', 'privileges', 'access_control', 'rbac', 'identity'
    }

    PROMPT_TEMPLATE = """You are a PostgreSQL expert. Convert the user's question (which may be in English, Kanglish/code-mixed Kannada-English, or Kannada script) into a valid PostgreSQL SELECT query using ONLY the tables and columns in the schema below.

Database Schema:
{schema}

User Role: {role}

CRITICAL SECURITY & SQL RULES:
1. Generate ONLY SELECT queries (or read-only WITH ... SELECT). No INSERT, UPDATE, DELETE, DROP, ALTER, etc.
2. FORBIDDEN TABLE ACCESS FOR NON-ADMIN ROLES:
   - If role is NOT 'admin' or 'superadmin', you MUST NOT query:
     users, user_roles, roles, permissions, role_permissions,
     tenants, audit_log, audit_logs, refresh_tokens, sessions, system_settings.
   - If the question asks about user management, roles, permissions, authentication, or admin data, respond with exactly: BLOCKED_QUERY
3. Return ONLY the SQL query, no explanations, no markdown fences, no commentary.
4. Double-check every table alias, column name, and JOIN ON foreign key against the schema above.
5. Add LIMIT 20 if no row limit is specified in the question.
6. Handle NULL values with IS NULL / IS NOT NULL / COALESCE where appropriate.

User Question: {question}

SQL:"""

    REPAIR_TEMPLATE = """The PostgreSQL query you generated failed with an error.

Database Schema:
{schema}

Foreign Key Join Paths (use these exact columns in JOIN ON):
{fk_hints}

Original Question: {question}
Failed SQL: {failed_sql}
PostgreSQL Error: {pg_error}

INSTRUCTIONS TO FIX:
- Fix ONLY the broken column or JOIN ON condition reported above using the schema and Foreign Key Join Paths.
- Keep all valid tables and joins intact; never create self-comparisons like `a.col = a.col`.
- Output ONLY the corrected PostgreSQL SELECT query (no explanation, no markdown):"""

    EXPLANATION_TEMPLATE = """You are a database expert. Explain the following SQL query in simple, plain English.

SQL Query:
{sql_query}

Database Schema:
{schema}

Provide a clear, concise explanation of what this query does, which tables it uses, and what results it will return. Keep it under 3 sentences. Do not use markdown or bullet points."""

    def __init__(
        self,
        model_name: str = "qwen2.5-coder:7b",
        ollama_base_url: str = "http://localhost:11434",
        allowed_tables: Optional[List[str]] = None,
        max_rows: int = 100,
        num_ctx: int = 8192,
        num_predict: int = 512,
    ):
        """
        Initialize the SQL generator with a local Ollama model.

        Args:
            model_name (str): Ollama model tag, e.g. "qwen2.5-coder:7b"
            ollama_base_url (str): Ollama server URL (default: localhost)
            allowed_tables (List[str]): Whitelist of allowed tables (None = all non-sensitive)
            max_rows (int): Maximum rows returned by any query
            num_ctx (int): Ollama context window size
            num_predict (int): Ollama max output tokens
        """
        self.model_name = model_name
        self.ollama_base_url = ollama_base_url
        self.allowed_tables = set(allowed_tables) if allowed_tables else None
        self.max_rows = max_rows

        self.llm = ChatOllama(
            model=self.model_name,
            base_url=self.ollama_base_url,
            temperature=0,
            num_gpu=-1,
            num_ctx=num_ctx,
            num_predict=num_predict,
            repeat_penalty=1.1,
        )
        self.repair_llm = ChatOllama(
            model=self.model_name,
            base_url=self.ollama_base_url,
            temperature=0.2,
            num_gpu=-1,
            num_ctx=num_ctx,
            num_predict=num_predict,
            repeat_penalty=1.1,
        )

        self.sql_prompt = ChatPromptTemplate.from_template(self.PROMPT_TEMPLATE)
        self.repair_prompt = ChatPromptTemplate.from_template(self.REPAIR_TEMPLATE)
        self.explanation_prompt = ChatPromptTemplate.from_template(self.EXPLANATION_TEMPLATE)

    # ------------------------------------------------------------------
    # Health check — called at startup by app.py
    # ------------------------------------------------------------------
    def health_check(self) -> Dict:
        """
        Ping the Ollama server and verify the model is loaded/available.
        Returns {'ok': True} or {'ok': False, 'error': '<reason>'}.
        """
        try:
            start = time.time()
            resp = self.llm.invoke("Reply with the single word: OK")
            elapsed = round(time.time() - start, 2)
            text = (resp.content or "").strip().upper()
            if "OK" in text:
                return {'ok': True, 'model': self.model_name, 'ping_seconds': elapsed}
            return {'ok': True, 'model': self.model_name,
                    'note': f'model responded: {text[:60]}', 'ping_seconds': elapsed}
        except Exception as exc:
            return {'ok': False, 'error': str(exc),
                    'hint': 'Make sure Ollama is running: `ollama serve` and the model is pulled.'}
    
    def generate_sql(self, question: str, schema_description: str, user_role: str = 'viewer') -> Optional[str]:
        """
        Generate SQL query from natural language question
        
        Args:
            question (str): User's natural language question
            schema_description (str): Database schema description
            user_role (str): Role of the authenticated user
            
        Returns:
            Optional[str]: Generated SQL query or None if blocked
        """
        # Format prompt with STRICT role awareness
        prompt = self.sql_prompt.format(
            schema=schema_description,
            role=user_role,
            question=question
        )
        
        # Generate SQL
        response = self.llm.invoke(prompt)
        sql_query = response.content.strip()
        
        # Clean up the response (remove markdown code blocks if present)
        sql_query = self._clean_sql(sql_query)
        
        # If LLM blocked it, return None
        if sql_query is None:
            return None
        
        return sql_query
    
    def _clean_sql(self, sql: str) -> str:
        """
        Clean SQL query from LLM response
        
        Args:
            sql (str): Raw SQL from LLM
            
        Returns:
            str: Cleaned SQL query or None if blocked
        """
        # Check if LLM rejected the query
        if 'BLOCKED_QUERY' in sql.upper():
            return None
        
        # Remove markdown code blocks
        sql = re.sub(r'```sql\n?', '', sql)
        sql = re.sub(r'```\n?', '', sql)
        
        # Remove leading/trailing whitespace
        sql = sql.strip()
        
        # Reject if LLM returned a block indicator
        if not sql or 'BLOCKED_QUERY' in sql.upper() or sql.upper() == 'BLOCKED':
            return None
        
        # Ensure it ends with semicolon
        if not sql.endswith(';'):
            sql += ';'
        
        return sql
    
    def sanitize_input(self, question: str) -> str:
        """
        Sanitize user input before sending to LLM
        Removes potential injection patterns
        """
        # Block common injection patterns
        dangerous_patterns = [
            r";\s*--",           # Comment injection
            r";\s*/\*",          # Block comment injection  
            r"\bOR\s+1\s*=\s*1\b",  # Boolean bypass
            r"\bOR\s+'\s*=\s*'",    # String boolean bypass
            r"\bAND\s+1\s*=\s*2\b", # Always false (data hiding)
            r"'\s*OR\s+'",        # String OR injection
            r"\bxor\b",           # XOR operator
            r"\bLIKE\s+'\%",      # Wildcard abuse
        ]
        
        sanitized = question
        for pattern in dangerous_patterns:
            if re.search(pattern, sanitized, re.IGNORECASE):
                security_logger.warning(f"Blocked dangerous pattern in input: {pattern}")
                sanitized = re.sub(pattern, '[BLOCKED]', sanitized, flags=re.IGNORECASE)
        
        return sanitized
    
    def extract_tables_from_sql(self, sql: str) -> Set[str]:
        """Extract normalized lowercase table names from FROM and JOIN clauses."""
        tables = set()
        # Match FROM and JOIN clauses (including optional schema prefix like public.film)
        patterns = [
            r'\bFROM\s+([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)?)',
            r'\bJOIN\s+([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)?)',
        ]
        for pattern in patterns:
            matches = re.findall(pattern, sql, re.IGNORECASE)
            for m in matches:
                tables.add(m.split('.')[-1].lower())
        return tables

    def _check_role_restrictions(self, question: str, role: str) -> Dict[str, any]:
        """Check role-based restrictions before generating SQL."""
        role = (role or 'viewer').lower()
        if role in ('superadmin', 'admin'):
            return {'allowed': True}

        question_lower = question.lower()

        # Check for blocked keywords as whole words (avoid false positives on substrings)
        found_keywords = [
            kw for kw in self.BLOCKED_KEYWORDS_FOR_NON_ADMIN
            if re.search(r'\b' + re.escape(kw) + r'\b', question_lower)
        ]

        if found_keywords:
            return {
                'allowed': False,
                'error': f'Query blocked: Your role ({role}) is not permitted to access or query administrative, user management, or authentication data. Blocked keywords detected: {", ".join(found_keywords[:3])}...'
            }
        return {'allowed': True}

    def validate_sql(self, sql: str, original_question: str = "", role: str = 'viewer') -> Dict[str, any]:
        """
        MAXIMUM SECURITY VALIDATION
        Zero tolerance for data damage or leakage
        """
        sql_upper = sql.upper().strip()
        query_hash = hashlib.sha256(sql.encode()).hexdigest()[:16]
        
        # ─────────────────────────────────────────────
        # LAYER 1: Forbidden keywords (write operations)
        # ─────────────────────────────────────────────
        forbidden_keywords = [
            'INSERT', 'UPDATE', 'DELETE', 'DROP', 'TRUNCATE', 
            'ALTER', 'CREATE', 'GRANT', 'REVOKE', 'COPY', 'EXECUTE',
            'VACUUM', 'ANALYZE', 'REINDEX', 'CLUSTER'
        ]
        
        for keyword in forbidden_keywords:
            if re.search(r'\b' + keyword + r'\b', sql_upper):
                security_logger.warning(f"Query {query_hash}: BLOCKED keyword '{keyword}'")
                return {
                    'valid': False,
                    'error': f'Query blocked: forbidden operation detected.',
                    'security_layer': 'forbidden_keywords'
                }
        
        # ─────────────────────────────────────────────
        # LAYER 2: Must be SELECT (or read-only WITH CTE ending in SELECT)
        # ─────────────────────────────────────────────
        if not (sql_upper.startswith('SELECT') or (sql_upper.startswith('WITH') and 'SELECT' in sql_upper)):
            security_logger.warning(f"Query {query_hash}: Not a SELECT statement")
            return {
                'valid': False,
                'error': 'Only SELECT queries are permitted.',
                'security_layer': 'select_only'
            }
        
        # ─────────────────────────────────────────────
        # LAYER 3: Block data exfiltration attacks
        # ─────────────────────────────────────────────
        dangerous_patterns = [
            (r'\bUNION\b', 'UNION attack - data exfiltration'),
            (r'\bUNION\s+ALL\b', 'UNION ALL attack'),
            (r'INTO\s+OUTFILE', 'File export attack'),
            (r'INTO\s+DUMPFILE', 'File dump attack'),
            (r'\bLOAD_FILE\b', 'File read attack'),
            (r'pg_read_file', 'PostgreSQL file read'),
            (r'pg_stat_file', 'PostgreSQL file stat'),
            (r'\bCOPY\s*\(', 'COPY command - potential file access'),
            (r'\bLO_EXPORT\b', 'Large object export'),
        ]
        
        for pattern, reason in dangerous_patterns:
            if re.search(pattern, sql_upper):
                security_logger.warning(f"Query {query_hash}: BLOCKED - {reason}")
                return {
                    'valid': False,
                    'error': f'Query blocked: potential data exfiltration.',
                    'security_layer': 'exfiltration'
                }
        
        # ─────────────────────────────────────────────
        # LAYER 4: Block schema/metadata enumeration
        # ─────────────────────────────────────────────
        metadata_patterns = [
            'INFORMATION_SCHEMA',
            'PG_CATALOG',
            'PG_SHADOW',      # User passwords
            'PG_AUTHID',      # Authentication identifiers
            'PG_STATISTIC',   # Table statistics
            'PG_DATABASE',
            'CURRENT_USER',
            'SESSION_USER',
            'VERSION()',      # Database version
            'INET_SERVER_ADDR',
            'INET_SERVER_PORT',
        ]
        
        for pattern in metadata_patterns:
            if pattern in sql_upper:
                security_logger.warning(f"Query {query_hash}: BLOCKED metadata access - {pattern}")
                return {
                    'valid': False,
                    'error': f'Query blocked: metadata enumeration not permitted.',
                    'security_layer': 'metadata'
                }
        
        # ─────────────────────────────────────────────
        # LAYER 5: Block boolean-based attacks
        # ─────────────────────────────────────────────
        boolean_patterns = [
            r"OR\s+['\"]?\s*['\"]?\s*=\s*['\"]?\s*['\"]?",  # OR ''=''
            r"OR\s+1\s*=\s*1\b",                               # OR 1=1
            r"OR\s+'1'\s*=\s*'1'",                            # OR '1'='1'
            r"OR\s+TRUE\b",                                    # OR TRUE
            r"AND\s+1\s*=\s*1\b.*AND\s+1\s*=\s*1",          # Multiple AND 1=1
        ]
        
        for pattern in boolean_patterns:
            if re.search(pattern, sql_upper):
                security_logger.warning(f"Query {query_hash}: BLOCKED boolean attack")
                return {
                    'valid': False,
                    'error': 'Query blocked: potential boolean-based injection.',
                    'security_layer': 'boolean_attack'
                }
        
        # ─────────────────────────────────────────────
        # LAYER 6: Block stacked/chained queries
        # ─────────────────────────────────────────────
        semicolon_count = sql.count(';')
        if semicolon_count > 1 or (semicolon_count == 1 and not sql.strip().endswith(';')):
            security_logger.warning(f"Query {query_hash}: BLOCKED stacked query")
            return {
                'valid': False,
                'error': 'Query blocked: multiple statements not permitted.',
                'security_layer': 'stacked_queries'
            }
        
        # ─────────────────────────────────────────────
        # LAYER 7: Sensitive table restrictions by role
        # ─────────────────────────────────────────────
        role = (role or 'viewer').lower()
        if role not in ('superadmin', 'admin'):
            queried_tables = self.extract_tables_from_sql(sql)
            blocked_tables = queried_tables & self.SENSITIVE_TABLES
            if blocked_tables:
                security_logger.warning(f"Query {query_hash}: BLOCKED sensitive tables for role '{role}': {blocked_tables}")
                return {
                    'valid': False,
                    'error': 'Query blocked: access to restricted internal tables is not allowed for your role.',
                    'security_layer': 'role_table_restriction'
                }

        # ─────────────────────────────────────────────
        # LAYER 8: Table allowlist validation
        # ─────────────────────────────────────────────
        if self.allowed_tables:
            allowed_lower = {t.lower() for t in self.allowed_tables}
            queried_tables = self.extract_tables_from_sql(sql)
            unauthorized = queried_tables - allowed_lower
            if unauthorized:
                security_logger.warning(f"Query {query_hash}: BLOCKED unauthorized tables: {unauthorized}")
                return {
                    'valid': False,
                    'error': f'Query blocked: access to unauthorized tables.',
                    'security_layer': 'table_allowlist'
                }
        
        # ─────────────────────────────────────────────
        # LAYER 9: Syntax validation
        # ─────────────────────────────────────────────
        if sql.count('(') != sql.count(')'):
            return {
                'valid': False,
                'error': 'Query rejected: unbalanced parentheses.',
                'security_layer': 'syntax'
            }
        
        # ─────────────────────────────────────────────
        # LAYER 9: Query complexity limits
        # ─────────────────────────────────────────────
        if len(sql) > 2000:
            security_logger.warning(f"Query {query_hash}: BLOCKED - too long ({len(sql)} chars)")
            return {
                'valid': False,
                'error': 'Query rejected: exceeds maximum length.',
                'security_layer': 'complexity'
            }
        
        # Log successful validation
        security_logger.info(f"Query {query_hash}: VALIDATED - {original_question[:50]}...")
        
        return {'valid': True, 'error': None, 'query_hash': query_hash}
    
    def explain_query(self, sql_query: str, schema_description: str) -> str:
        """
        Generate human-readable explanation of SQL query
        
        Args:
            sql_query (str): SQL query to explain
            schema_description (str): Database schema description
            
        Returns:
            str: Natural language explanation
        """
        # Format prompt
        prompt = self.explanation_prompt.format(
            sql_query=sql_query,
            schema=schema_description
        )
        
        # Generate explanation
        response = self.llm.invoke(prompt)
        explanation = response.content.strip()
        
        return explanation
    
    def generate_and_validate(
        self,
        question: str,
        schema_description: str,
        user_role: str = 'analyst',
        query_executor=None,
        schema_analyzer=None,
        max_repairs: int = 0,
    ) -> Dict:
        """
        Single unified NL->SQL pipeline used by both the Flask API and ModelRunner:
        role check -> input sanitization -> LLM generation -> 9-layer validation
        -> optional PostgreSQL execution-guided repair using structured SchemaAnalyzer metadata.
        """
        safe_check = self._check_role_restrictions(question, user_role)
        if not safe_check['allowed']:
            return {
                'success': False,
                'sql': None,
                'valid': False,
                'validation_error': safe_check['error'],
                'error': None,
                'security_layer': 'role_restriction',
                'raw_response': '',
                'latency_seconds': 0.0,
                'exec_result': None,
            }

        sanitized_question = self.sanitize_input(question)
        prompt = self.sql_prompt.format(
            schema=schema_description,
            role=user_role,
            question=sanitized_question,
        )

        t0 = time.time()
        try:
            resp = self.llm.invoke(prompt)
            raw = (resp.content or '').strip()
            latency = round(time.time() - t0, 3)
        except Exception as exc:
            return {
                'success': False,
                'sql': None,
                'valid': False,
                'validation_error': None,
                'error': str(exc),
                'raw_response': '',
                'latency_seconds': round(time.time() - t0, 3),
                'exec_result': None,
            }

        cleaned = self._clean_sql(raw)
        if cleaned is None:
            return {
                'success': False,
                'sql': None,
                'valid': False,
                'validation_error': 'Model returned BLOCKED_QUERY or empty',
                'error': None,
                'security_layer': 'llm_blocked',
                'raw_response': raw,
                'latency_seconds': latency,
                'exec_result': None,
            }

        validation = self.validate_sql(cleaned, original_question=question, role=user_role)
        exec_result = None

        if validation['valid'] and query_executor is not None and max_repairs > 0:
            fk_hints = (
                schema_analyzer.get_foreign_keys_text()
                if schema_analyzer is not None
                else "(see schema above)"
            )
            for _ in range(max_repairs):
                exec_result = query_executor.execute_query(cleaned)
                if exec_result.get('success') or not exec_result.get('error'):
                    break
                pg_err = exec_result['error']
                if schema_analyzer is not None:
                    pg_err = schema_analyzer.diagnose_sql_error(cleaned, pg_err)

                rep_prompt = self.repair_prompt.format(
                    schema=schema_description,
                    fk_hints=fk_hints,
                    question=sanitized_question,
                    failed_sql=cleaned,
                    pg_error=pg_err,
                )
                rt0 = time.time()
                try:
                    rep_resp = self.repair_llm.invoke(rep_prompt)
                    rep_raw = (rep_resp.content or '').strip()
                except Exception:
                    break
                latency = round(latency + (time.time() - rt0), 3)
                rep_cleaned = self._clean_sql(rep_raw)
                if not rep_cleaned:
                    break
                rep_val = self.validate_sql(rep_cleaned, original_question=question, role=user_role)
                if not rep_val['valid']:
                    break
                cleaned = rep_cleaned
                validation = rep_val
                raw = f"{raw}\n-- [REPAIRED] --\n{rep_raw}"
                exec_result = None

        return {
            'success': validation['valid'],
            'sql': cleaned,
            'valid': validation['valid'],
            'validation_error': validation.get('error'),
            'error': None,
            'security_layer': validation.get('security_layer'),
            'query_hash': validation.get('query_hash'),
            'raw_response': raw,
            'latency_seconds': latency,
            'exec_result': exec_result,
        }

    def process_question(
        self, 
        question: str, 
        schema_description: str,
        user_role: str = 'viewer',
        query_executor=None,
        schema_analyzer=None,
        max_repairs: int = 0,
    ) -> Dict:
        """
        Complete NL->SQL pipeline for the web API (includes plain-English explanation).
        """
        try:
            res = self.generate_and_validate(
                question=question,
                schema_description=schema_description,
                user_role=user_role,
                query_executor=query_executor,
                schema_analyzer=schema_analyzer,
                max_repairs=max_repairs,
            )
            if not res['valid']:
                out = {
                    'success': False,
                    'error': res['validation_error'] or res['error'] or f"Query rejected for role ({user_role}).",
                    'security_layer': res.get('security_layer', 'unknown'),
                }
                if res.get('sql'):
                    out['sql'] = res['sql']
                return out

            sql_query = res['sql']
            if 'LIMIT' not in sql_query.upper():
                sql_query = sql_query.rstrip(';')
                sql_query = f"{sql_query} LIMIT {self.max_rows};"

            explanation = self.explain_query(sql_query, schema_description)
            return {
                'success': True,
                'sql': sql_query,
                'explanation': explanation,
                'query_hash': res.get('query_hash'),
            }
        except Exception as e:
            security_logger.error(f"Processing error: {str(e)}")
            return {
                'success': False,
                'error': 'Query processing failed. Please try rephrasing your question.'
            }
