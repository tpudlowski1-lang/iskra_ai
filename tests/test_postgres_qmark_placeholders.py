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


    def test_rejects_unterminated_sql_lexical_constructs(self):
        invalid_statements = (
            "SELECT ? WHERE note = 'unterminated ?",
            'SELECT ? WHERE "unterminated ?',
            "SELECT ? /* unterminated ?",
            "SELECT ? WHERE body = $tag$unterminated ?",
        )
        for statement in invalid_statements:
            with self.subTest(statement=statement):
                with self.assertRaisesRegex(ValueError, "Unterminated"):
                    _convert_qmark_placeholders(statement)

    def test_allows_line_comment_at_end_of_statement(self):
        self.assertEqual(
            _convert_qmark_placeholders("SELECT ? -- trailing ? comment"),
            "SELECT %s -- trailing ? comment",
        )


if __name__ == "__main__":
    unittest.main()
