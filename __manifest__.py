{
    'name': 'Project Dashboard v19 Community',
    'version': '19.0.2.0.0',
    'summary': 'Separated Client & Internal Dashboard and Modernized Technical Dashboard',
    'description': """
        Project Dashboard for Odoo 19
        =============================
        - Client & Internal Dashboard: Classic executive overview with project detail drill-down
        - Technical Dashboard: Modernized interactive Team & Individual Performance Hub
          with Team Workspace, Project Portfolio & Individual Distribution, exact integer counts
          for Tasks/Subtasks, SDLC Phases, Stages, Completed vs Open, Overdue, Client Pending
          Actions, Open Risks & Issues, Rework, and Cancelled tasks.
    """,
    'category': 'Project',
    'author': 'Top Technologies',
    'depends': ['project', 'mail', 'web', 'hr_timesheet'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'security/ir.rule.xml',
        'data/project_task_type_data.xml',
        'data/project_project_data.xml',
        'data/demo_data_simple.xml',
        'views/project_project_views.xml',
        'views/project_task_views.xml',
        'views/project_dashboard_views.xml',
        'views/menus.xml',
        'views/project_milestone_views.xml',
        'views/project_hierarchy_convert_wizard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            '/web/static/lib/Chart/Chart.js',
            # Client & Internal Dashboard (Classic)
            'project_dashboard_v19c/static/src/css/project_dashboard.css',
            'project_dashboard_v19c/static/src/xml/project_dashboard.xml',
            'project_dashboard_v19c/static/src/js/project_dashboard.js',
            # Technical Dashboard (New Performance Hub)
            'project_dashboard_v19c/static/src/css/performance_hub.css',
            'project_dashboard_v19c/static/src/xml/performance_hub.xml',
            'project_dashboard_v19c/static/src/js/performance_hub.js',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
    'post_init_hook': 'post_init_hook',
}
