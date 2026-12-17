"""
pre-migrate for 19.0.1.0.19
Add priority and category columns to project_internal_request before
the view XML is validated against the database schema.
"""


def migrate(cr, version):
    cr.execute("SELECT to_regclass('public.project_internal_request')")
    if not cr.fetchone()[0]:
        return

    cr.execute("""
        ALTER TABLE project_internal_request
            ADD COLUMN IF NOT EXISTS priority VARCHAR,
            ADD COLUMN IF NOT EXISTS category VARCHAR;

        UPDATE project_internal_request
           SET priority = 'medium'
         WHERE priority IS NULL;

        UPDATE project_internal_request
           SET category = 'other'
         WHERE category IS NULL;
    """)
