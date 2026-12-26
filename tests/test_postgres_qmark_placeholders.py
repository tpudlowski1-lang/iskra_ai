import unittest

from iskra.security.postgres_credentials import _convert_qmark_placeholders


class QmarkPlaceholderConversionTests(unittest.TestCase):
    def test_converts_only_unquoted_bind_markers(self):
        statement = "SELECT ? AS value, '?' AS literal, \"?\" AS identifier -- ? comment\nWHERE id = ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s AS value, '?' AS literal, \"?\" AS identifier -- ? comment\nWHERE id = %s",
        )

    def test_preserves_nested_block_and_dollar_quoted_bodies(self):
        statement = "SELECT ? /* outer ? /* nested ? */ still ? */ WHERE note = $$?$$ AND id = ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s /* outer ? /* nested ? */ still ? */ WHERE note = $$?$$ AND id = %s",
        )


    def test_standard_string_backslash_does_not_escape_closing_quote(self):
        statement = "SELECT ? WHERE note = 'path\\' AND id = ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s WHERE note = 'path\\' AND id = %s",
        )

    def test_escape_string_backslash_escapes_quote(self):
        statement = "SELECT ? WHERE note = E'it\\'s ?' AND id = ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s WHERE note = E'it\\'s ?' AND id = %s",
        )


    def test_backslash_escape_requires_immediate_E_prefix(self):
        statement = "SELECT ?, E, 'path\\\\', ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s, E, 'path\\\\', %s",
        )

    def test_preserves_escaped_single_quotes(self):
        statement = "SELECT ? WHERE note = 'it''s ?' AND id = ?"
        self.assertEqual(
            _convert_qmark_placeholders(statement),
            "SELECT %s WHERE note = 'it''s ?' AND id = %s",
        )


class StatementExecutorIntegrationTests(unittest.TestCase):
    def test_executor_preserves_all_quoted_and_commented_question_marks(self):
        from iskra.security.postgres_credentials import _StatementExecutor

        class RecordingConnection:
            def __init__(self):
                self.calls = []

            def execute(self, statement, parameters):
                self.calls.append((statement, parameters))
                return "executed"

        connection = RecordingConnection()
        executor = _StatementExecutor(connection)
        parameters = ("tenant-a",)
        statement = (
            "SELECT E'it\\\\'s ?' AS escaped, $?$ AS body, "
            '"?" AS identifier -- ? comment\\n'
            "WHERE tenant_id = ?"
        )
        expected = (
            "SELECT E'it\\\\'s ?' AS escaped, $?$ AS body, "
            '"?" AS identifier -- ? comment\\n'
            "WHERE tenant_id = %s"
        )

        self.assertEqual(executor.execute(statement, parameters), "executed")
        self.assertEqual(connection.calls, [(expected, parameters)])

    def test_executor_converts_only_bind_markers_and_preserves_parameters(self):
        from iskra.security.postgres_credentials import _StatementExecutor

        class RecordingConnection:
            def __init__(self):
                self.calls = []

            def execute(self, statement, parameters):
                self.calls.append((statement, parameters))
                return "executed"

        connection = RecordingConnection()
        executor = _StatementExecutor(connection)
        parameters = ("tenant-a", "literal ? value")
        result = executor.execute(
            "SELECT '?' AS literal, tenant_id FROM records WHERE tenant_id = ? AND note = ?",
            parameters,
        )

        self.assertEqual(result, "executed")
        self.assertEqual(
            connection.calls,
            [("SELECT '?' AS literal, tenant_id FROM records WHERE tenant_id = %s AND note = %s",
              parameters)],
        )


if __name__ == "__main__":
    unittest.main()
