/**
 * Client-side SQL Evaluator (mirrors packages/benchmark/evaluator.py)
 * Computes Exact Match, Table Partial Match, Token/Clause Similarity,
 * client-side read-only validation, and order-insensitive row comparison.
 */

window.SqlEvaluator = (function () {
    const FORBIDDEN_KEYWORDS = [
        'INSERT', 'UPDATE', 'DELETE', 'DROP', 'ALTER', 'TRUNCATE',
        'CREATE', 'REPLACE', 'GRANT', 'REVOKE', 'EXEC', 'EXECUTE', 'MERGE'
    ];

    const SQL_CLAUSES = [
        'SELECT', 'FROM', 'JOIN', 'WHERE', 'GROUP BY', 'HAVING', 'ORDER BY', 'LIMIT'
    ];

    function normaliseSql(sql) {
        if (!sql) return '';
        return sql
            .toLowerCase()
            .trim()
            .replace(/;+\s*$/, '')
            .replace(/\s+/g, ' ');
    }

    function extractTables(sql) {
        const tables = new Set();
        if (!sql) return tables;
        const patterns = [
            /\bFROM\s+([a-zA-Z_][a-zA-Z0-9_]*)/gi,
            /\bJOIN\s+([a-zA-Z_][a-zA-Z0-9_]*)/gi
        ];
        for (const regex of patterns) {
            let match;
            while ((match = regex.exec(sql)) !== null) {
                tables.add(match[1].toLowerCase());
            }
        }
        return tables;
    }

    function partialMatch(genSql, goldSql) {
        const goldTables = extractTables(goldSql);
        if (goldTables.size === 0) return 1.0;
        const genTables = extractTables(genSql);
        let matched = 0;
        for (const t of goldTables) {
            if (genTables.has(t)) matched += 1;
        }
        return matched / goldTables.size;
    }

    function exactMatch(genSql, goldSql) {
        if (!genSql || !goldSql) return false;
        return normaliseSql(genSql) === normaliseSql(goldSql);
    }

    function tokeniseSql(sql) {
        const norm = normaliseSql(sql);
        if (!norm) return [];
        const tokens = norm.match(/[a-z_][a-z0-9_.]*|[0-9]+(?:\.[0-9]+)?|'[^']*'|[=<>!]+|\*/g);
        return tokens || [];
    }

    function extractClauses(sql) {
        const present = new Set();
        if (!sql) return present;
        const upper = sql.toUpperCase();
        for (const clause of SQL_CLAUSES) {
            const re = new RegExp(`\\b${clause.replace(' ', '\\s+')}\\b`);
            if (re.test(upper)) {
                present.add(clause);
            }
        }
        return present;
    }

    function computeTokenSimilarity(genSql, goldSql) {
        const a = new Set(tokeniseSql(genSql));
        const b = new Set(tokeniseSql(goldSql));
        if (a.size === 0 && b.size === 0) return 1.0;
        if (a.size === 0 || b.size === 0) return 0.0;
        let intersection = 0;
        for (const tok of a) {
            if (b.has(tok)) intersection += 1;
        }
        const union = a.size + b.size - intersection;
        return union === 0 ? 0 : intersection / union;
    }

    function computeClauseScore(genSql, goldSql) {
        const goldClauses = extractClauses(goldSql);
        if (goldClauses.size === 0) return 1.0;
        const genClauses = extractClauses(genSql);
        let hit = 0;
        for (const c of goldClauses) {
            if (genClauses.has(c)) hit += 1;
        }
        return hit / goldClauses.size;
    }

    function validateSqlClientSide(sql) {
        if (!sql || !sql.trim()) {
            return { valid: false, reason: 'Empty SQL' };
        }
        const trimmed = sql.trim();
        if (!/^(SELECT|WITH)\b/i.test(trimmed)) {
            return { valid: false, reason: 'Only SELECT / CTE queries allowed' };
        }
        // Check stacked queries (semicolon followed by non-whitespace)
        if (/;\s*\S+/.test(trimmed)) {
            return { valid: false, reason: 'Stacked queries detected' };
        }
        for (const kw of FORBIDDEN_KEYWORDS) {
            const re = new RegExp(`\\b${kw}\\b`, 'i');
            if (re.test(trimmed)) {
                return { valid: false, reason: `Forbidden keyword: ${kw}` };
            }
        }
        let depth = 0;
        for (const ch of trimmed) {
            if (ch === '(') depth += 1;
            if (ch === ')') depth -= 1;
            if (depth < 0) return { valid: false, reason: 'Unbalanced parentheses' };
        }
        if (depth !== 0) {
            return { valid: false, reason: 'Unbalanced parentheses' };
        }
        if (trimmed.length > 2000) {
            return { valid: false, reason: 'Exceeds 2000-char limit' };
        }
        return { valid: true, reason: 'Valid read-only SELECT' };
    }

    function normaliseValue(val) {
        if (val === null || val === undefined) return '<NULL>';
        if (typeof val === 'boolean') return val ? 'true' : 'false';
        if (typeof val === 'number') return String(Number(val));
        const s = String(val).trim();
        if (/^-?\d+(\.\d+)?$/.test(s)) {
            return String(Number(s));
        }
        return s;
    }

    function rowsEqual(rowsA, rowsB) {
        if (!Array.isArray(rowsA) || !Array.isArray(rowsB)) return null;
        const norm = (rows) =>
            rows
                .map((r) =>
                    Object.values(r)
                        .map(normaliseValue)
                        .sort()
                        .join('|')
                )
                .sort();
        const a = norm(rowsA);
        const b = norm(rowsB);
        if (a.length !== b.length) return false;
        return a.every((val, i) => val === b[i]);
    }

    function evaluatePair(genSql, goldSql, execMeta = {}) {
        const validation = validateSqlClientSide(genSql);
        const isValidSql =
            typeof execMeta.is_valid_sql === 'boolean'
                ? execMeta.is_valid_sql
                : validation.valid;

        const hasGold = Boolean(goldSql && goldSql.trim());
        const exact = hasGold ? exactMatch(genSql, goldSql) : false;
        const partial = hasGold && genSql ? partialMatch(genSql, goldSql) : 0;
        const tokenSim = hasGold && genSql ? computeTokenSimilarity(genSql, goldSql) : 0;
        const clauseScore = hasGold && genSql ? computeClauseScore(genSql, goldSql) : 0;

        const goldTables = extractTables(goldSql);
        const genTables = extractTables(genSql);
        const matchedTables = [...goldTables].filter((t) => genTables.has(t));
        const missingTables = [...goldTables].filter((t) => !genTables.has(t));
        const extraTables = [...genTables].filter((t) => !goldTables.has(t));

        let execMatch = null;
        if (typeof execMeta.execution_match === 'boolean') {
            execMatch = execMeta.execution_match;
        } else if (Array.isArray(execMeta.rows) && Array.isArray(execMeta.gold_rows)) {
            execMatch = rowsEqual(execMeta.rows, execMeta.gold_rows);
        }

        // Composite accuracy percentage for display
        // If execution_match is known and true -> 100%; if exact_match -> 100%;
        // otherwise weighted combination of partial table match, clause match, and token Jaccard.
        let accuracyPercent = 0;
        if (hasGold && genSql) {
            if (exact || execMatch === true) {
                accuracyPercent = 100;
            } else {
                const weighted = 0.4 * partial + 0.25 * clauseScore + 0.35 * tokenSim;
                accuracyPercent = Math.round(weighted * 100);
            }
        }

        return {
            hasGold,
            isValidSql,
            validationReason: validation.reason,
            exactMatch: exact,
            partialMatch: Number(partial.toFixed(3)),
            tokenSimilarity: Number(tokenSim.toFixed(3)),
            clauseScore: Number(clauseScore.toFixed(3)),
            executionMatch: execMatch,
            accuracyPercent,
            matchedTables,
            missingTables,
            extraTables,
        };
    }

    return {
        normaliseSql,
        extractTables,
        partialMatch,
        exactMatch,
        validateSqlClientSide,
        rowsEqual,
        evaluatePair,
    };
})();
