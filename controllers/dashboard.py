from datetime import datetime, timedelta, date

from odoo import http

from odoo.http import request

from odoo.exceptions import AccessError

SDLC_PHASE_LABELS = (
    'Planning',
    'Requirement Analysis',
    'In Development',
    'Testing & Review',
    'Implemented',
    'Rework',
    'On Hold',
    'Cancelled',
)
INTERNAL_PHASE_LABELS = ('New', 'In Progress', 'Done', 'Cancelled')

SDLC_PHASE_COLORS = {
    'Planning': '#f59e0b',
    'Requirement Analysis': '#8b5cf6',
    'In Development': '#3b82f6',
    'Testing & Review': '#06b6d4',
    'Implemented': '#10b981',
    'Rework': '#ef4444',
    'On Hold': '#f97316',
    'Cancelled': '#64748b',
    'New': '#f59e0b',
    'Done': '#10b981',
}

def is_task_done(t):
    if t.stage_id and (t.stage_id.name == 'Cancelled' or 'cancel' in t.stage_id.name.lower()):
        return False
    if hasattr(t, 'state') and t.state == '1_canceled':
        return False
    if t.stage_id and t.stage_id.name == 'Done':
        return True
    if t.stage_id:
        project = t.project_id or (t.parent_id.project_id if t.parent_id else False)
        if project and project.x_project_type in ('internal', 'technical') and canonical_internal_stage_label(t.stage_id.name) == 'Implemented':
            return True
    if hasattr(t, 'state') and t.state == '1_done':
        return True
    return False

def canonical_internal_stage_label(name):
    """Map legacy task stages to one of the dashboard's SDLC buckets."""
    label = ' '.join((name or '').strip().replace('&', 'and').replace('-', ' ').lower().split())
    aliases = {
        'new': 'Planning',
        'planning': 'Planning',
        'requirement analysis': 'Requirement Analysis',
        'requirements analysis': 'Requirement Analysis',
        'in development': 'In Development',
        'development': 'In Development',
        'in progress': 'In Development',
        'in process': 'In Development',
        'inprocess': 'In Development',
        'running': 'In Development',
        'testing and review': 'Testing & Review',
        'testing review': 'Testing & Review',
        'testing': 'Testing & Review',
        'test and review': 'Testing & Review',
        'rework': 'Rework',
        're work': 'Rework',
        'on hold': 'On Hold',
        'implemented': 'Implemented',
        'done': 'Implemented',
        'complete': 'Implemented',
        'completed': 'Implemented',
        'cancelled': 'Cancelled',
        'canceled': 'Cancelled',
    }
    return aliases.get(label, 'Other')

def canonical_dashboard_stage_label(name, project_type):
    """Return the stage bucket used by the selected project dashboard."""
    if project_type == 'technical':
        return canonical_internal_stage_label(name)
    label = ' '.join((name or '').strip().lower().split())
    aliases = {
        'new': 'New', 'planning': 'New',
        'in progress': 'In Progress', 'inprocess': 'In Progress',
        'in process': 'In Progress', 'in development': 'In Progress',
        'requirement analysis': 'In Progress', 'testing & review': 'In Progress',
        'rework': 'In Progress', 'on hold': 'In Progress',
        'done': 'Done', 'implemented': 'Done', 'completed': 'Done',
        'cancelled': 'Cancelled', 'canceled': 'Cancelled',
    }
    return aliases.get(label, 'Other')

def to_date(val):

    if not val:

        return None

    if isinstance(val, datetime):

        return val.date()

    return val

def is_task_overdue(t, today_date=None):
    """Live overdue check.

    The stored ``x_is_overdue`` flag is only recomputed when the deadline or the
    stage changes, so a task whose deadline passes later keeps ``False``.
    Dashboards must compare the deadline with today instead.
    """
    if not t.date_deadline or is_task_done(t):
        return False
    if t.stage_id and 'cancel' in (t.stage_id.name or '').lower():
        return False
    if hasattr(t, 'state') and t.state == '1_canceled':
        return False
    deadline = to_date(t.date_deadline)
    return bool(deadline and deadline < (today_date or datetime.now().date()))

def comparison_windows(date_filter, today_date):
    """Return current and previous equal-length windows for KPI comparisons."""
    if date_filter == 'day':
        current_start = today_date
        current_end = today_date + timedelta(days=1)
        previous_start = today_date - timedelta(days=1)
        return current_start, current_end, previous_start, current_start
    if date_filter == 'week':
        current_start = today_date - timedelta(days=today_date.weekday())
        previous_start = current_start - timedelta(days=7)
        elapsed = (today_date - current_start).days + 1
        current_end = today_date + timedelta(days=1)
        previous_end = previous_start + timedelta(days=elapsed)
        return current_start, current_end, previous_start, previous_end
    if date_filter == 'month':
        current_start = today_date.replace(day=1)
        previous_start = (current_start - timedelta(days=1)).replace(day=1)
        elapsed = (today_date - current_start).days + 1
        current_end = today_date + timedelta(days=1)
        previous_end = min(previous_start + timedelta(days=elapsed), current_start)
        return current_start, current_end, previous_start, previous_end
    if date_filter == 'quarter':
        q_month = ((today_date.month - 1) // 3) * 3 + 1
        current_start = today_date.replace(month=q_month, day=1)
        prev_year = current_start.year if current_start.month > 3 else (current_start.year - 1)
        prev_month = (current_start.month - 3) if current_start.month > 3 else (current_start.month + 9)
        previous_start = date(prev_year, prev_month, 1)
        elapsed = (today_date - current_start).days + 1
        current_end = today_date + timedelta(days=1)
        previous_end = min(previous_start + timedelta(days=elapsed), current_start)
        return current_start, current_end, previous_start, previous_end
    if date_filter == 'year':
        current_start = today_date.replace(month=1, day=1)
        previous_start = current_start.replace(year=current_start.year - 1)
        elapsed = (today_date - current_start).days + 1
        current_end = today_date + timedelta(days=1)
        previous_end = min(previous_start + timedelta(days=elapsed), current_start)
        return current_start, current_end, previous_start, previous_end
    return None

def period_metric_trend(records, predicate, date_getter, windows, *, inverse=False, neutral_tone=False, label='records'):
    """Describe event-count change between selected and preceding periods."""
    if not windows:
        return {
            'value': '—', 'icon': 'fa-arrow-right', 'class': 'pd_trend_neutral',
            'title': 'All Time selected; no previous period comparison applies.',
        }
    current_start, current_end, previous_start, previous_end = windows

    def count_between(start, end):
        count = 0
        for record in records:
            if not predicate(record):
                continue
            event_date = to_date(date_getter(record))
            if event_date and start <= event_date < end:
                count += 1
        return count

    current_count = count_between(current_start, current_end)
    previous_count = count_between(previous_start, previous_end)
    delta = current_count - previous_count
    direction = 'up' if delta > 0 else 'down' if delta < 0 else 'neutral'
    tone_direction = ('down' if direction == 'up' else 'up') if inverse else direction
    tone = 'pd_trend_neutral' if neutral_tone or tone_direction == 'neutral' else ('pd_trend_up' if tone_direction == 'up' else 'pd_trend_down')
    icon = {'up': 'fa-arrow-up', 'down': 'fa-arrow-down', 'neutral': 'fa-arrow-right'}[direction]
    value = f'+{delta}' if delta > 0 else str(delta)
    title = f'{label}: {current_count} in the selected period vs {previous_count} in the previous comparable period.'
    return {'value': value, 'icon': icon, 'class': tone, 'title': title}

def add_metric_trend(kpis, key, records, predicate, date_getter, windows, **kwargs):
    trend = period_metric_trend(records, predicate, date_getter, windows, **kwargs)
    kpis[f'{key}_trend'] = trend['value']
    kpis[f'{key}_trend_icon'] = trend['icon']
    kpis[f'{key}_trend_class'] = trend['class']
    kpis[f'{key}_trend_title'] = trend['title']

def get_task_descendants(Task, roots):

    """Fetch every subtask level below roots so dashboard totals stay complete."""

    descendants = Task.browse()

    frontier = roots

    seen_ids = set(roots.ids)

    while frontier:

        children = Task.search([('parent_id', 'in', frontier.ids)])

        new_children = children.filtered(lambda task: task.id not in seen_ids)

        if not new_children:

            break

        seen_ids.update(new_children.ids)

        descendants |= new_children

        frontier = new_children

    return descendants

def get_daily_log_data(tasks, date_filter, today_date):

    """Return recent daily log entries for the supplied dashboard tasks."""

    if 'project.task.log' not in request.env or not tasks:

        return {

            'enabled': 'project.task.log' in request.env,

            'items': [],

            'total': 0,

            'domain': [('id', '=', 0)],

        }

    domain = [('task_id', 'in', tasks.ids)]

    if date_filter == 'day':

        domain += [('date', '=', today_date)]

    elif date_filter == 'month':

        domain += [('date', '>=', today_date.replace(day=1)), ('date', '<=', today_date)]

    elif date_filter == 'year':

        domain += [('date', '>=', today_date.replace(month=1, day=1)), ('date', '<=', today_date)]

    DailyLog = request.env['project.task.log'].sudo()

    total = DailyLog.search_count(domain)

    logs = DailyLog.search(domain, order='date desc, id desc', limit=5)

    items = []

    for log in logs:

        task = log.task_id

        project = task.project_id or task.parent_id.project_id

        items.append({

            'id': log.id,

            'task_id': task.id,

            'name': log.description or task.name,

            'task_name': task.name,

            'project': project.name if project else '',

            'logged_by': log.user_id.name,

            'date': log.date.strftime('%b %d, %Y') if log.date else '',

            'is_done': is_task_done(task),

        })

    return {

        'enabled': True,

        'items': items,

        'total': total,

        'domain': [

            [field, operator, value.isoformat() if hasattr(value, 'isoformat') else value]

            for field, operator, value in domain

        ],

    }

class ProjectDashboardController(http.Controller):

    @http.route('/project_dashboard_v19c/data', type='jsonrpc', auth='user')
    def get_dashboard_data(self, project_type='client', date_filter='month', employee_id=None, **kwargs):
        """Return all data needed for the project dashboard."""
        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Only Project team members can access the project dashboard.")

        if project_type == 'client':
            return self._get_client_dashboard_data()
        elif project_type == 'technical':
            return self._get_technical_dashboard_data(date_filter=date_filter, employee_id=employee_id)
        else:
            return self._get_internal_dashboard_data(date_filter=date_filter, project_type='internal')

    # ══════════════════════════════════════════════════════════════════════

    # CLIENT DASHBOARD (100% UNTOUCHED ORIGINAL LOGIC)

    # ══════════════════════════════════════════════════════════════════════

    def _get_client_dashboard_data(self):

        Project = request.env["project.project"].sudo()

        Task = request.env["project.task"].sudo()

        now = datetime.now()

        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        # ── KPI: Project counts ──

        all_projects = Project.search([('x_project_type', '=', 'client')])

        total_projects = len(all_projects)

        status_counts = {'new': 0, 'in_progress': 0, 'on_hold': 0, 'done': 0, 'cancelled': 0}
        for p in all_projects:
            status = p.x_project_status or 'new'
            status_counts[status] = status_counts.get(status, 0) + 1

        active_projects = status_counts.get('in_progress', 0)
        on_hold_projects = status_counts.get('on_hold', 0)
        completed_projects = status_counts.get('done', 0)
        cancelled_projects = status_counts.get('cancelled', 0)

        # ── KPI: Task counts ──

        parent_tasks = Task.search([('project_id.x_project_type', '=', 'client'), ('project_id', '!=', False)])

        subtasks = Task.search([('parent_id', 'in', parent_tasks.ids)]) if parent_tasks else Task.browse()

        all_tasks = parent_tasks | subtasks

        total_tasks = len(all_tasks)

        overdue_tasks_list = all_tasks.filtered(lambda t: t.x_is_overdue)

        overdue_tasks = len(overdue_tasks_list)

        total_subtasks = len(subtasks)

        total_timesheet_hours = 0.0

        if 'account.analytic.line' in request.env and all_projects:

            AnalyticLine = request.env['account.analytic.line'].sudo()

            ts_agg = AnalyticLine.read_group(

                [('project_id', 'in', all_projects.ids)],

                ['unit_amount'],

                []

            )

            if ts_agg:

                total_timesheet_hours = round(ts_agg[0].get('unit_amount', 0.0), 1)

        # ── Projects by Status (donut) ──

        projects_by_status = [

            {'label': 'Planning',        'count': status_counts['new'],         'key': 'new'},

            {'label': 'In Development',  'count': status_counts['in_progress'], 'key': 'in_progress'},

            {'label': 'On Hold',         'count': status_counts['on_hold'],     'key': 'on_hold'},

            {'label': 'Implemented',     'count': status_counts['done'],         'key': 'done'},

            {'label': 'Cancelled',       'count': status_counts['cancelled'],   'key': 'cancelled'},

        ]

        # ── Tasks by Stage (donut) ──

        stage_data = {}

        for task in all_tasks:

            if is_task_done(task):

                stage_name = 'Done'

            else:

                stage_name = task.stage_id.name if task.stage_id else 'Unknown'

            stage_data[stage_name] = stage_data.get(stage_name, 0) + 1

        stage_order = ['New', 'In Progress', 'Done', 'Cancelled']

        for s in stage_data:

            if s not in stage_order:

                stage_order.append(s)

        tasks_by_stage = [{'label': s, 'count': stage_data.get(s, 0)} for s in stage_order if stage_data.get(s, 0) > 0]

        # ── Project Progress (bar chart) ──

        progress_buckets = {'0-25': 0, '26-50': 0, '51-75': 0, '76-99': 0, '100': 0}

        progress_bucket_ids = {'0-25': [], '26-50': [], '51-75': [], '76-99': [], '100': []}

        for project in all_projects:

            p_tasks = parent_tasks.filtered(lambda t: t.project_id.id == project.id)

            p_subtasks = subtasks.filtered(lambda t: t.parent_id.id in p_tasks.ids)

            project_tasks = p_tasks | p_subtasks

            if not project_tasks:

                progress_buckets['0-25'] += 1

                progress_bucket_ids['0-25'].append(project.id)

                continue

            done_count = len(project_tasks.filtered(is_task_done))

            pct = (done_count / len(project_tasks)) * 100

            if pct <= 25:

                bucket = '0-25'

            elif pct <= 50:

                bucket = '26-50'

            elif pct <= 75:

                bucket = '51-75'

            elif pct < 100:

                bucket = '76-99'

            else:

                bucket = '100'

            progress_buckets[bucket] += 1

            progress_bucket_ids[bucket].append(project.id)

        project_progress = [

            {'label': '0-25%',  'count': progress_buckets['0-25'],  'project_ids': progress_bucket_ids['0-25']},

            {'label': '26-50%', 'count': progress_buckets['26-50'], 'project_ids': progress_bucket_ids['26-50']},

            {'label': '51-75%', 'count': progress_buckets['51-75'], 'project_ids': progress_bucket_ids['51-75']},

            {'label': '76-99%', 'count': progress_buckets['76-99'], 'project_ids': progress_bucket_ids['76-99']},

            {'label': '100%',   'count': progress_buckets['100'],   'project_ids': progress_bucket_ids['100']},

        ]

        # ── Top 5 Projects ──

        top_projects = []

        for project in all_projects.filtered(lambda p: p.x_project_status == 'in_progress')[:10]:

            p_tasks = parent_tasks.filtered(lambda t: t.project_id.id == project.id)

            p_subtasks = subtasks.filtered(lambda t: t.parent_id.id in p_tasks.ids)

            project_tasks = p_tasks | p_subtasks

            if not project_tasks:

                pct = 0

            else:

                done_count = len(project_tasks.filtered(is_task_done))

                pct = round((done_count / len(project_tasks)) * 100)

            top_projects.append({

                'id': project.id,

                'name': project.name,

                'progress': pct,

                'total_tasks': len(project_tasks),

                'done_tasks': len(project_tasks.filtered(is_task_done)),

            })

        top_projects = sorted(top_projects, key=lambda x: x['progress'], reverse=True)[:5]

        # ── Resource Utilization ──

        user_tasks = {}

        for task in all_tasks:

            for user in task.user_ids:

                if user.id not in user_tasks:

                    user_tasks[user.id] = {'name': user.name, 'total': 0, 'done': 0}

                user_tasks[user.id]['total'] += 1

                if is_task_done(task):

                    user_tasks[user.id]['done'] += 1

        resource_utilization = []

        for uid, data in user_tasks.items():

            if data['total'] > 0:

                util_pct = round((data['done'] / data['total']) * 100)

                resource_utilization.append({

                    'user_id': uid,

                    'name': data['name'],

                    'utilization': util_pct,

                    'done_tasks': data['done'],

                    'total_tasks': data['total'],

                })

        resource_utilization = sorted(resource_utilization, key=lambda x: x['utilization'], reverse=True)[:6]

        # ── Overdue Tasks ──

        overdue_task_data = []

        for task in overdue_tasks_list[:10]:

            task_dl = to_date(task.date_deadline)

            days_overdue = (today.date() - task_dl).days if task_dl else 0

            overdue_task_data.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'days_overdue': days_overdue,

                'stage': task.stage_id.name if task.stage_id else '',

            })

        overdue_task_data = sorted(overdue_task_data, key=lambda x: x['days_overdue'], reverse=True)

        # ── Upcoming Deadlines ──

        next_30_days = today.date() + timedelta(days=30)

        upcoming = parent_tasks.filtered(

            lambda t: to_date(t.date_deadline) and today.date() <= to_date(t.date_deadline) <= next_30_days and not is_task_done(t)

        )

        upcoming_subtasks = subtasks.filtered(

            lambda t: to_date(t.date_deadline) and today.date() <= to_date(t.date_deadline) <= next_30_days and not is_task_done(t)

        )

        upcoming = (upcoming | upcoming_subtasks).sorted('date_deadline')[:5]

        upcoming_deadlines = []

        for task in upcoming:

            task_dl = to_date(task.date_deadline)

            days_left = (task_dl - today.date()).days if task_dl else 0

            upcoming_deadlines.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'deadline': task.date_deadline.strftime('%m/%d/%Y') if task.date_deadline else '',

                'days_left': days_left,

            })

        # ── Recently Created Tasks (last 3 days) ──

        three_days_ago = now - timedelta(days=3)

        recent_tasks = (parent_tasks | subtasks).filtered(

            lambda t: t.create_date and t.create_date.strftime('%Y-%m-%d %H:%M:%S') >= three_days_ago.strftime('%Y-%m-%d %H:%M:%S')

        ).sorted('create_date', reverse=True)[:5]

        recent_activities = []

        for task in recent_tasks:

            assignees = ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned'

            recent_activities.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'assignees': assignees,

                'stage': task.stage_id.name if task.stage_id else '',

                'created': task.create_date.strftime('%b %d, %H:%M') if task.create_date else '',

            })

        # ── Alerts ──

        alerts = []

        if overdue_tasks > 0:

            alerts.append({

                'level': 'danger',

                'message': f'{overdue_tasks} task(s) are overdue',

            })

        stale_date = today - timedelta(days=14)

        stale_projects = Project.search([

            ('x_project_type', '=', 'client'),

            ('x_project_status', '=', 'in_progress'),

            ('write_date', '<', stale_date.strftime('%Y-%m-%d %H:%M:%S')),

        ])

        if stale_projects:

            alerts.append({

                'level': 'warning',

                'message': f'{len(stale_projects)} project(s) have had no updates in 14 days',

            })

        due_in_7 = (parent_tasks | subtasks).filtered(

            lambda t: to_date(t.date_deadline) and today.date() <= to_date(t.date_deadline) <= (today.date() + timedelta(days=7)) and not is_task_done(t)

        )

        if due_in_7:

            alerts.append({

                'level': 'info',

                'message': f'{len(due_in_7)} task(s) due in the next 7 days',

            })

        # ── Timesheet Summary ──

        timesheet_summary = []

        if 'account.analytic.line' in request.env:

            AnalyticLine = request.env['account.analytic.line'].sudo()

            timesheets = AnalyticLine.read_group(

                [('project_id', 'in', all_projects.ids)],

                ['project_id', 'unit_amount'],

                ['project_id']

            )

            for ts in timesheets:

                project_id_val = ts['project_id'][0] if ts['project_id'] else False

                project_name = ts['project_id'][1] if ts['project_id'] else 'Unknown'

                if project_id_val:

                    timesheet_summary.append({

                        'project_id': project_id_val,

                        'project_name': project_name,

                        'total_hours': round(ts['unit_amount'], 2) if ts.get('unit_amount') else 0.0,

                    })

            timesheet_summary = sorted(timesheet_summary, key=lambda x: x['total_hours'], reverse=True)[:10]

        return {
            'kpis': {
                'total_projects': total_projects,
                'active_projects': active_projects,
                'on_hold_projects': on_hold_projects,
                'completed_projects': completed_projects,
                'cancelled_projects': cancelled_projects,
                'total_tasks': total_tasks,
                'overdue_tasks': overdue_tasks,
            },
            'projects_by_status': projects_by_status,
            'tasks_by_stage': tasks_by_stage,
            'project_progress': project_progress,
            'top_projects': top_projects,
            'resource_utilization': resource_utilization,
            'overdue_task_data': overdue_task_data,
            'upcoming_deadlines': upcoming_deadlines,
            'recent_activities': recent_activities,
            'alerts': alerts,
            'timesheet_summary': timesheet_summary,
        }

    # ══════════════════════════════════════════════════════════════════════

    # INTERNAL DASHBOARD (LAYOUT OF SCREENSHOT 2 & DYNAMIC DATABASE DATA)

    # ══════════════════════════════════════════════════════════════════════

    def _get_internal_dashboard_data(self, date_filter='month', project_type='internal'):

        Project = request.env["project.project"].sudo()

        Task = request.env["project.task"].sudo()

        now = datetime.now()

        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        today_date = today.date()

        if date_filter == 'day':

            start_date = today_date

        elif date_filter == 'month':

            start_date = today_date.replace(day=1)

        elif date_filter == 'year':

            start_date = today_date.replace(month=1, day=1)

        else:

            start_date = None

        all_projects = Project.search([('x_project_type', '=', project_type)])
        trend_projects = all_projects

        if start_date:

            filtered_projs = all_projects.filtered(

                lambda p: (to_date(p.create_date) and to_date(p.create_date) >= start_date)

                or (to_date(p.write_date) and to_date(p.write_date) >= start_date)

                or (p.x_project_status in ('new', 'in_progress', 'on_hold'))

            )

            if filtered_projs:

                all_projects = filtered_projs

        total_projects = len(all_projects)

        status_counts = {'new': 0, 'in_progress': 0, 'on_hold': 0, 'done': 0, 'cancelled': 0}
        for p in all_projects:
            status = p.x_project_status or 'new'
            status_counts[status] = status_counts.get(status, 0) + 1

        active_projects = status_counts.get('in_progress', 0)
        on_hold_projects = status_counts.get('on_hold', 0)
        completed_projects = status_counts.get('done', 0)
        cancelled_projects = status_counts.get('cancelled', 0)

        parent_tasks = Task.search([('project_id.x_project_type', '=', project_type), ('project_id', '!=', False), ('parent_id', '=', False)])
        trend_parent_tasks = parent_tasks

        if start_date:

            filtered_tasks = parent_tasks.filtered(

                lambda t: (to_date(t.create_date) and to_date(t.create_date) >= start_date)

                or (to_date(t.date_deadline) and to_date(t.date_deadline) >= start_date)

                or (to_date(t.write_date) and to_date(t.write_date) >= start_date)

                or (t.project_id.id in all_projects.ids and not is_task_done(t))

            )

            if filtered_tasks:

                parent_tasks = filtered_tasks

        subtasks = get_task_descendants(Task, parent_tasks)

        all_tasks = parent_tasks | subtasks

        trend_subtasks = get_task_descendants(Task, trend_parent_tasks)

        trend_tasks = trend_parent_tasks | trend_subtasks

        total_tasks = len(all_tasks)

        total_subtasks = len(subtasks)

        overdue_tasks_list = all_tasks.filtered(lambda t: t.x_is_overdue)

        overdue_tasks = len(overdue_tasks_list)

        # Projects by status (donut)

        total_p_cnt = total_projects or 1

        # Use simple labels for internal, SDLC labels for technical
        if project_type == 'technical':
            projects_by_status = [
                {'label': 'Planning',       'count': status_counts['new'],         'key': 'new',         'pct': round(status_counts['new'] * 100.0 / total_p_cnt, 1)},
                {'label': 'In Development', 'count': status_counts['in_progress'], 'key': 'in_progress', 'pct': round(status_counts['in_progress'] * 100.0 / total_p_cnt, 1)},
                {'label': 'On Hold',        'count': status_counts['on_hold'],     'key': 'on_hold',     'pct': round(status_counts['on_hold'] * 100.0 / total_p_cnt, 1)},
                {'label': 'Implemented',    'count': status_counts['done'],        'key': 'done',        'pct': round(status_counts['done'] * 100.0 / total_p_cnt, 1)},
                {'label': 'Cancelled',      'count': status_counts['cancelled'],   'key': 'cancelled',   'pct': round(status_counts['cancelled'] * 100.0 / total_p_cnt, 1)},
            ]
        else:
            projects_by_status = [
                {'label': 'New',         'count': status_counts['new'],         'key': 'new',         'pct': round(status_counts['new'] * 100.0 / total_p_cnt, 1)},
                {'label': 'In Progress', 'count': status_counts['in_progress'], 'key': 'in_progress', 'pct': round(status_counts['in_progress'] * 100.0 / total_p_cnt, 1)},
                {'label': 'On Hold',     'count': status_counts['on_hold'],     'key': 'on_hold',     'pct': round(status_counts['on_hold'] * 100.0 / total_p_cnt, 1)},
                {'label': 'Done',        'count': status_counts['done'],        'key': 'done',        'pct': round(status_counts['done'] * 100.0 / total_p_cnt, 1)},
                {'label': 'Cancelled',   'count': status_counts['cancelled'],   'key': 'cancelled',   'pct': round(status_counts['cancelled'] * 100.0 / total_p_cnt, 1)},
            ]

        # SDLC Phases · Tasks by Stage (donut: Main Tasks vs Subtasks)
        stage_order = list(INTERNAL_PHASE_LABELS if project_type == 'internal' else SDLC_PHASE_LABELS)
        def _build_int_sdlc_breakdown(task_set, is_subtask=False):
            st_data = {}
            st_ids = {}
            sdlc_key_map = {
                'planning': 'Planning',
                'requirement_analysis': 'Requirement Analysis',
                'in_development': 'In Development',
                'testing_review': 'Testing & Review',
                'rework': 'Rework',
                'implemented': 'Implemented',
                'on_hold': 'On Hold',
                'cancelled': 'Cancelled',
            }
            for t in task_set:
                if is_subtask and hasattr(t, 'x_sdlc_phase') and t.x_sdlc_phase:
                    st_name = sdlc_key_map.get(t.x_sdlc_phase, 'Planning')
                elif t.stage_id:
                    st_name = canonical_dashboard_stage_label(t.stage_id.name, project_type)
                else:
                    st_name = 'Planning' if project_type == 'technical' else 'New'
                st_data[st_name] = st_data.get(st_name, 0) + 1
                st_ids.setdefault(st_name, []).append(t.id)

            tot = sum(st_data.get(s, 0) for s in stage_order) or 1
            breakdown = [
                {
                    'label': s,
                    'count': st_data.get(s, 0),
                    'pct': round(st_data.get(s, 0) * 100.0 / tot, 1),
                    'task_ids': st_ids.get(s, []),
                    'color': SDLC_PHASE_COLORS.get(s, '#64748b'),
                }
                for s in stage_order
            ]
            return breakdown, sum(st_data.get(s, 0) for s in stage_order)

        main_tasks_by_stage, main_tasks_sdlc_total = _build_int_sdlc_breakdown(parent_tasks, is_subtask=False)
        subtasks_by_stage, subtasks_sdlc_total = _build_int_sdlc_breakdown(subtasks, is_subtask=True)
        all_tasks_by_stage, all_tasks_sdlc_total = _build_int_sdlc_breakdown(all_tasks, is_subtask=False)
        tasks_by_stage = main_tasks_by_stage

        # ── Task Status Overview & Tasks by Project ──
        completed_tasks_count = len(all_tasks.filtered(is_task_done))
        completed_cnt = completed_tasks_count
        remaining_cnt = max(0, total_tasks - completed_cnt)
        completed_pct = round((completed_cnt * 100.0) / total_tasks) if total_tasks else 0
        remaining_pct = max(0, 100 - completed_pct) if total_tasks else 0
        task_status_overview = {
            'total_tasks': total_tasks,
            'completed_count': completed_cnt,
            'remaining_count': remaining_cnt,
            'completed_pct': completed_pct,
            'remaining_pct': remaining_pct,
        }

        # ── Schedule & Delivery Performance Reporting ──
        completed_tasks_set = all_tasks.filtered(is_task_done)
        completed_on_time_list = []
        completed_delayed_list = []

        for t in completed_tasks_set:
            is_on_time = False
            if t.completed_date and t.end_date:
                is_on_time = (t.completed_date <= t.end_date)
            elif t.date_end and t.date_deadline:
                is_on_time = (t.date_end <= t.date_deadline)
            elif t.completed_date and t.date_deadline:
                is_on_time = (t.completed_date <= to_date(t.date_deadline))
            else:
                is_on_time = True

            if is_on_time:
                completed_on_time_list.append(t.id)
            else:
                completed_delayed_list.append(t.id)

        cancelled_tasks_set = all_tasks.filtered(lambda t: t.state == '1_canceled' or (t.stage_id and 'cancel' in t.stage_id.name.lower()))
        active_undone = all_tasks.filtered(lambda t: not is_task_done(t) and t.id not in cancelled_tasks_set.ids)

        active_overdue_set = active_undone.filtered(lambda t: t.x_is_overdue or (t.date_deadline and to_date(t.date_deadline) < today_date))
        active_on_track_set = active_undone.filtered(lambda t: t.id not in active_overdue_set.ids)

        tot_planned = len(all_tasks) or 1
        tot_completed = len(completed_tasks_set) or 1
        on_time_cnt = len(completed_on_time_list)
        delayed_cnt = len(completed_delayed_list)
        on_track_cnt = len(active_on_track_set)
        overdue_cnt = len(active_overdue_set)
        cancelled_cnt = len(cancelled_tasks_set)

        delivery_reporting = {
            'total_planned': len(all_tasks),
            'parent_tasks_count': len(parent_tasks),
            'subtasks_count': len(subtasks),
            'completed_total': len(completed_tasks_set),
            'completed_on_time': on_time_cnt,
            'completed_on_time_pct': round((on_time_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'completed_delayed': delayed_cnt,
            'completed_delayed_pct': round((delayed_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'active_on_track': on_track_cnt,
            'active_on_track_pct': round((on_track_cnt * 100.0) / tot_planned, 1),
            'active_overdue': overdue_cnt,
            'active_overdue_pct': round((overdue_cnt * 100.0) / tot_planned, 1),
            'cancelled': cancelled_cnt,
            'cancelled_pct': round((cancelled_cnt * 100.0) / tot_planned, 1),
            'on_time_delivery_rate': round((on_time_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'bar_on_time_pct': round((on_time_cnt * 100.0) / tot_planned, 1),
            'bar_delayed_pct': round((delayed_cnt * 100.0) / tot_planned, 1),
            'bar_on_track_pct': round((on_track_cnt * 100.0) / tot_planned, 1),
            'bar_overdue_pct': round((overdue_cnt * 100.0) / tot_planned, 1),
            'bar_cancelled_pct': round((cancelled_cnt * 100.0) / tot_planned, 1),
            'on_time_task_ids': completed_on_time_list,
            'delayed_task_ids': completed_delayed_list,
            'on_track_task_ids': active_on_track_set.ids,
            'overdue_task_ids': active_overdue_set.ids,
            'cancelled_task_ids': cancelled_tasks_set.ids,
            'all_task_ids': all_tasks.ids,
        }

        PROJECT_PALETTE = ["#3b82f6", "#f59e0b", "#8b5cf6", "#06b6d4", "#ec4899", "#10b981", "#64748b"]
        project_task_counts = {}
        for t in all_tasks:
            proj = t.project_id or (t.parent_id.project_id if t.parent_id else False)
            if proj:
                project_task_counts[proj] = project_task_counts.get(proj, 0) + 1

        sorted_proj_tasks = sorted(project_task_counts.items(), key=lambda x: x[1], reverse=True)
        tot_proj_task_cnt = sum(c for _, c in sorted_proj_tasks) or total_tasks or 1

        tasks_by_project = []
        if len(sorted_proj_tasks) > 6:
            top_slice = sorted_proj_tasks[:5]
            other_slice = sorted_proj_tasks[5:]
            for idx, (p, cnt) in enumerate(top_slice):
                pct = round((cnt * 100.0) / tot_proj_task_cnt)
                tasks_by_project.append({
                    'project_id': p.id,
                    'name': p.name,
                    'count': cnt,
                    'pct': pct,
                    'color': PROJECT_PALETTE[idx % len(PROJECT_PALETTE)],
                })
            other_cnt = sum(c for _, c in other_slice)
            if other_cnt > 0:
                other_pct = max(1, round((other_cnt * 100.0) / tot_proj_task_cnt))
                tasks_by_project.append({
                    'project_id': False,
                    'name': 'Others',
                    'count': other_cnt,
                    'pct': other_pct,
                    'color': PROJECT_PALETTE[5 % len(PROJECT_PALETTE)],
                })
        else:
            for idx, (p, cnt) in enumerate(sorted_proj_tasks):
                pct = round((cnt * 100.0) / tot_proj_task_cnt)
                tasks_by_project.append({
                    'project_id': p.id,
                    'name': p.name,
                    'count': cnt,
                    'pct': pct,
                    'color': PROJECT_PALETTE[idx % len(PROJECT_PALETTE)],
                })

        if tasks_by_project and tot_proj_task_cnt > 0:
            sum_pct = sum(item['pct'] for item in tasks_by_project)
            if sum_pct != 100:
                tasks_by_project[0]['pct'] += (100 - sum_pct)

        # Top 5 Projects (Icon instead of emoji)

        top_projects = []

        for project in all_projects[:10]:

            p_t = parent_tasks.filtered(lambda t: t.project_id.id == project.id)

            p_st = subtasks.filtered(lambda t: t.project_id.id == project.id or t.parent_id.id in p_t.ids)

            proj_tasks = p_t | p_st

            if not proj_tasks:

                pct = 0

            else:

                done_c = len(proj_tasks.filtered(is_task_done))

                pct = round((done_c / len(proj_tasks)) * 100)

            # Health score from latest snapshot
            health_status = 'not_rated'
            health_score = 0
            if 'project.dashboard.snapshot' in request.env:
                snap = request.env['project.dashboard.snapshot'].sudo().search(
                    [('project_id', '=', project.id)], order='snapshot_date desc', limit=1
                )
                if snap:
                    health_status = snap.health_status or 'not_rated'
                    health_score = snap.health_score or 0

            top_projects.append({

                'id': project.id,

                'name': project.name,

                'progress': pct,

                'total_tasks': len(proj_tasks),

                'done_tasks': len(proj_tasks.filtered(is_task_done)),

                'health_status': health_status,

                'health_score': health_score,

            })

        top_projects = sorted(top_projects, key=lambda x: (x['progress'], x['total_tasks']), reverse=True)[:5]

        # Resource Utilization

        user_tasks = {}

        for task in all_tasks:

            for user in task.user_ids:

                if user.id not in user_tasks:

                    user_tasks[user.id] = {'name': user.name, 'total': 0, 'done': 0}

                user_tasks[user.id]['total'] += 1

                if is_task_done(task):

                    user_tasks[user.id]['done'] += 1

        resource_utilization = []

        for uid, data in user_tasks.items():

            if data['total'] > 0:

                open_tasks = data['total'] - data['done']
                # workload_pct: percentage of open tasks out of all open tasks across all users (capped 100)
                util_pct = round((data['done'] / data['total']) * 100)

                resource_utilization.append({

                    'user_id': uid,

                    'name': data['name'],

                    'utilization': util_pct,

                    'done_tasks': data['done'],

                    'open_tasks': open_tasks,

                    'total_tasks': data['total'],

                })

        resource_utilization = sorted(resource_utilization, key=lambda x: x['open_tasks'], reverse=True)[:5]

        daily_log_data = get_daily_log_data(all_tasks, date_filter, today_date)

        daily_tasks = daily_log_data['items']

        daily_tasks_total = daily_log_data['total']

        # Main Tasks & Subtasks (Separated)

        main_and_subtasks = []

        for task in parent_tasks:

            children = subtasks.filtered(lambda child: child.parent_id.id == task.id)

            children_data = []

            for c in children:

                children_data.append({

                    'id': c.id,

                    'name': c.name,

                    'stage': c.stage_id.name if c.stage_id else 'New',

                    'is_done': is_task_done(c),

                    'deadline': c.date_deadline.strftime('%b %d, %Y') if c.date_deadline else '',

                })

            children_data = children_data[:5]

            sub_count = len(children)

            sub_done = len(children.filtered(is_task_done))

            if sub_count > 0:

                pct = round((sub_done / sub_count) * 100)

            else:

                pct = 100 if is_task_done(task) else 0

            if is_task_done(task) or (sub_count > 0 and sub_done == sub_count):

                status_label = 'Completed'

                status_color = 'success'

            elif pct > 0 or (task.stage_id and task.stage_id.name in ('In Progress', 'In Development', 'Testing & Review')):

                status_label = 'In Progress'

                status_color = 'primary'

            elif task.stage_id and canonical_internal_stage_label(task.stage_id.name) == 'Planning':

                status_label = 'Planning'

                status_color = 'warning'

            elif task.stage_id and 'rework' in task.stage_id.name.lower():

                status_label = 'Re-Work'

                status_color = 'danger'

            else:

                status_label = 'Not Started'

                status_color = 'secondary'

            main_and_subtasks.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else '',

                'subtasks_count': sub_count,

                'done_subtasks': sub_done,

                'subtask_str': f"{sub_done}/{sub_count}" if sub_count > 0 else ("1/1" if is_task_done(task) else "0/1"),

                'progress': pct,

                'status': status_label,

                'status_color': status_color,

                'due_date': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else (task.create_date.strftime('%b %d, %Y') if task.create_date else 'No Date'),

                'subtasks': children_data,

            })

        # SDLC Workflow Tracking (replacing milestones & approvals, highlighting Planning & Re-Work)

        # ── SDLC Workflow: 1 row per project, phase derived from x_project_status ──
        # Mapping: new->Planning, in_progress->In Development, on_hold->On Hold,
        #          done->Implemented, cancelled->Cancelled
        _STATUS_TO_SDLC = {
            'new':         ('Planning',       'In Planning',   'info',      'Pending',  'warning', False, True),
            'in_progress': ('In Development', 'In Progress',   'primary',   'In Progress', 'info', False, False),
            'on_hold':     ('On Hold',        'On Hold',       'warning',   'Pending',  'warning', False, False),
            'done':        ('Implemented',    'Completed',     'success',   'Approved', 'success', False, False),
            'cancelled':   ('Cancelled',      'Cancelled',     'secondary', 'N/A',      'secondary', False, False),
        }

        # SDLC Workflow & Stage Tracking: take technical projects (1 row per project)
        sdlc_projects = Project.search([('x_project_type', '=', 'technical')])
        if not sdlc_projects and project_type != 'technical':
            sdlc_projects = all_projects

        sdlc_workflow = []

        for proj in sdlc_projects:

            all_p_tasks = Task.search([('project_id', '=', proj.id)])

            p_t = all_p_tasks.filtered(lambda t: not t.parent_id)

            task_count = len(all_p_tasks)

            done_cnt = len(all_p_tasks.filtered(is_task_done))

            pct = round(done_cnt * 100 / task_count) if task_count else 0

            proj_status = proj.x_project_status or 'new'

            phase, status_lbl, status_color, approval_lbl, approval_color, is_rework, is_planning =                 _STATUS_TO_SDLC.get(proj_status, _STATUS_TO_SDLC['new'])

            # Due date: use first task deadline, else project create date
            due = None
            for t in p_t:
                if t.date_deadline:
                    due = t.date_deadline.strftime('%b %d, %Y')
                    break
            if not due and proj.create_date:
                due = proj.create_date.strftime('%b %d, %Y')
            due = due or 'Active'

            sdlc_workflow.append({

                'project_id': proj.id,

                'project_name': proj.name,

                'phase': phase,

                'task_count': task_count,

                'progress': pct,

                'status': status_lbl,

                'status_color': status_color,

                'approval': approval_lbl,

                'approval_color': approval_color,

                'due_date': due,

                'is_rework': is_rework,

                'is_planning': is_planning,

            })

        # Overdue tasks

        overdue_task_data = []

        for task in overdue_tasks_list[:5]:

            task_dl = to_date(task.date_deadline)

            days_od = (today_date - task_dl).days if task_dl else 1

            overdue_task_data.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'days_overdue': days_od,

                'time_ago': f"{days_od} days ago",

                'stage': task.stage_id.name if task.stage_id else '',

            })

        overdue_task_data = sorted(overdue_task_data, key=lambda x: x['days_overdue'], reverse=True)

        # Upcoming deadlines

        upcoming = (parent_tasks | subtasks).filtered(

            lambda t: to_date(t.date_deadline) and to_date(t.date_deadline) >= today_date and not is_task_done(t)

        ).sorted('date_deadline')[:5]

        if not upcoming:

            upcoming = (parent_tasks | subtasks).filtered(lambda t: t.date_deadline and not is_task_done(t)).sorted('date_deadline')[:5]

        upcoming_deadlines = []

        for task in upcoming:

            task_dl = to_date(task.date_deadline)

            days_left = (task_dl - today_date).days if task_dl else 0

            upcoming_deadlines.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'deadline': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else 'Upcoming',

                'days_left': days_left,

            })

        # Recently created tasks

        recent_tasks = (parent_tasks | subtasks).sorted('create_date', reverse=True)[:5]

        recent_activities = []

        for task in recent_tasks:

            delta = now - task.create_date if task.create_date else timedelta(hours=2)

            if delta.days == 0:

                hrs = delta.seconds // 3600

                time_ago = f"{max(1, hrs)} hours ago" if hrs > 0 else f"{max(1, delta.seconds // 60)} mins ago"

            elif delta.days == 1:

                time_ago = "1 day ago"

            else:

                time_ago = f"{delta.days} days ago"

            assignees = ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned'

            recent_activities.append({

                'id': task.id,

                'name': task.name,

                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),

                'assignees': assignees,

                'stage': task.stage_id.name if task.stage_id else '',

                'created': task.create_date.strftime('%b %d, %H:%M') if task.create_date else '',

                'time_ago': time_ago,

            })

        # Alerts

        alerts = []

        if overdue_tasks > 0:

            alerts.append({

                'level': 'danger',

                'message': f"{overdue_tasks} tasks are overdue",

            })

        rework_count = len(all_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t)))

        if rework_count > 0:

            alerts.append({

                'level': 'warning',

                'message': f"{rework_count} task(s) require re-work",

            })

        stale_date = today - timedelta(days=21)

        stale_projects = all_projects.filtered(

            lambda p: p.x_project_status == 'in_progress' and p.write_date and p.write_date < stale_date

        )

        if stale_projects:

            alerts.append({

                'level': 'warning',

                'message': f"{len(stale_projects)} project(s) have had no updates in 14 days",

            })

        main_tasks_total = len(main_and_subtasks)

        main_and_subtasks = main_and_subtasks[:5]

        sdlc_workflow_total = len(sdlc_workflow) if sdlc_workflow else 0

        sdlc_workflow = sdlc_workflow[:5] if sdlc_workflow else []

        recent_activities_total = len(recent_activities)

        recent_activities = recent_activities[:5]

        kpis = {
            'total_projects': total_projects,
            'active_projects': active_projects,
            'on_hold_projects': on_hold_projects,
            'completed_projects': completed_projects,
            'cancelled_projects': cancelled_projects,
            'total_tasks': total_tasks,
            'total_main_tasks': len(parent_tasks),
            'total_subtasks': total_subtasks,
            'overdue_tasks': overdue_tasks,
        }

        windows = comparison_windows(date_filter, today_date)
        add_metric_trend(kpis, 'total_projects', trend_projects, lambda p: True, lambda p: p.create_date, windows, label='Projects created')
        add_metric_trend(kpis, 'active_projects', trend_projects, lambda p: p.x_project_status == 'in_progress', lambda p: p.write_date, windows, label='Active projects updated')
        add_metric_trend(kpis, 'on_hold_projects', trend_projects, lambda p: p.x_project_status == 'on_hold', lambda p: p.write_date, windows, neutral_tone=True, label='On-hold projects updated')
        add_metric_trend(kpis, 'completed_projects', trend_projects, lambda p: p.x_project_status == 'done', lambda p: p.write_date, windows, label='Completed projects updated')
        add_metric_trend(kpis, 'cancelled_projects', trend_projects, lambda p: p.x_project_status == 'cancelled', lambda p: p.write_date, windows, neutral_tone=True, label='Cancelled projects updated')
        add_metric_trend(kpis, 'total_tasks', trend_tasks, lambda t: True, lambda t: t.create_date, windows, label='Tasks created')
        add_metric_trend(kpis, 'total_main_tasks', trend_parent_tasks, lambda t: True, lambda t: t.create_date, windows, label='Main tasks created')
        add_metric_trend(kpis, 'total_subtasks', trend_subtasks, lambda t: True, lambda t: t.create_date, windows, label='Subtasks created')
        add_metric_trend(kpis, 'overdue_tasks', trend_tasks, lambda t: t.x_is_overdue and not is_task_done(t), lambda t: t.date_deadline, windows, inverse=True, label='Tasks newly overdue')

        internal_requests_data = []
        internal_requests_total = 0
        if 'project.internal.request' in request.env:
            InternalReq = request.env['project.internal.request'].sudo()
            requests = InternalReq.search([('project_id.x_project_type', '=', 'internal')], order='create_date desc, id desc')
            internal_requests_total = len(requests)
            for req in requests[:5]:
                internal_requests_data.append({
                    'id': req.id,
                    'name': req.name,
                    'project_id': req.project_id.id,
                    'project_name': req.project_id.name,
                    'assignees': ', '.join(req.user_ids.mapped('name')) if req.user_ids else 'Unassigned',
                    'date_start': req.date_start.strftime('%b %d, %Y') if req.date_start else '',
                    'date_deadline': req.date_deadline.strftime('%b %d, %Y') if req.date_deadline else 'No deadline',
                    'description': req.description or '',
                    'status': req.status,
                    'status_label': dict(req._fields['status'].selection).get(req.status, (req.status or '').capitalize()),
                    'priority': req.priority if hasattr(req, 'priority') else 'medium',
                    'category': req.category if hasattr(req, 'category') else 'other',
                })

        return {

            'kpis': kpis,
            'task_status_overview': task_status_overview,
            'delivery_reporting': delivery_reporting,
            'tasks_by_project': tasks_by_project,

            'projects_by_status': projects_by_status,

            'tasks_by_stage': main_tasks_by_stage,
            'main_tasks_by_stage': main_tasks_by_stage,
            'subtasks_by_stage': subtasks_by_stage,
            'all_tasks_by_stage': all_tasks_by_stage,
            'main_tasks_sdlc_total': main_tasks_sdlc_total,
            'subtasks_sdlc_total': subtasks_sdlc_total,
            'all_tasks_sdlc_total': all_tasks_sdlc_total,
            'sdlc_phases_total_tasks': main_tasks_sdlc_total,

            'project_progress': [],

            'top_projects': top_projects,

            'resource_utilization': resource_utilization,

            'internal_requests': internal_requests_data,
            'internal_requests_total': internal_requests_total,

            'main_and_subtasks': main_and_subtasks,

            'subtask_ids': subtasks.ids,

            'main_tasks_total': main_tasks_total,

            'sdlc_workflow': sdlc_workflow,

            'sdlc_workflow_total': sdlc_workflow_total,

            'overdue_task_data': overdue_task_data,

            'daily_tasks': daily_tasks,

            'daily_tasks_total': daily_tasks_total,

            'daily_logs_enabled': daily_log_data['enabled'],

            'daily_log_domain': daily_log_data['domain'],

            'upcoming_deadlines': upcoming_deadlines,

            'recent_activities': recent_activities,

            'recent_activities_total': recent_activities_total,

            'alerts': alerts,

            'timesheet_summary': [],

        }

    # ══════════════════════════════════════════════════════════════════════
    # TECHNICAL DASHBOARD (SDLC WORKFLOW, TEAM ROSTER & DAILY WORKSTREAM)
    # ══════════════════════════════════════════════════════════════════════
    def _get_technical_dashboard_data(self, date_filter='month', employee_id=None):
        Project = request.env["project.project"].sudo()
        Task = request.env["project.task"].sudo()
        Users = request.env["res.users"].sudo()

        now = datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_date = today.date()

        if date_filter == 'day':
            start_date = today_date
        elif date_filter == 'week':
            start_date = today_date - timedelta(days=today_date.weekday())
        elif date_filter == 'month':
            start_date = today_date.replace(day=1)
        elif date_filter == 'quarter':
            q_month = ((today_date.month - 1) // 3) * 3 + 1
            start_date = today_date.replace(month=q_month, day=1)
        elif date_filter == 'year':
            start_date = today_date.replace(month=1, day=1)
        else:
            start_date = None

        all_projects = Project.search([('x_project_type', '=', 'technical'), ('active', '=', True)])
        trend_projects = all_projects

        if start_date:
            all_projects = all_projects.filtered(
                lambda p: (to_date(p.create_date) and to_date(p.create_date) >= start_date)
                or (to_date(p.write_date) and to_date(p.write_date) >= start_date)
                or (hasattr(p, 'date_start') and to_date(p.date_start) and to_date(p.date_start) >= start_date)
            )

        total_projects = len(all_projects)
        status_counts = {'new': 0, 'in_progress': 0, 'on_hold': 0, 'done': 0, 'cancelled': 0}
        for p in all_projects:
            status = p.x_project_status or 'new'
            status_counts[status] = status_counts.get(status, 0) + 1

        on_hold_projects = status_counts.get('on_hold', 0)
        completed_projects = status_counts.get('done', 0)
        cancelled_projects = status_counts.get('cancelled', 0)

        # ── Daily Logs Processing (Active Projects determined strictly by Daily Logs) ──
        DailyLog = request.env['project.task.log'].sudo() if 'project.task.log' in request.env else None
        projects_with_logs = set()
        projects_with_period_logs = set()
        project_log_counts = {}
        latest_log_by_user = {}
        latest_log_by_project = {}

        if DailyLog is not None:
            all_tech_logs = DailyLog.search([('project_id', 'in', all_projects.ids)], order='date desc, id desc')
            for log in all_tech_logs:
                pid = log.project_id.id
                projects_with_logs.add(pid)
                project_log_counts[pid] = project_log_counts.get(pid, 0) + 1

                uid = log.user_id.id
                if uid not in latest_log_by_user:
                    latest_log_by_user[uid] = log

                if pid not in latest_log_by_project:
                    latest_log_by_project[pid] = log

            if start_date:
                period_logs = all_tech_logs.filtered(lambda l: l.date and l.date >= start_date)
                projects_with_period_logs = set(period_logs.mapped('project_id.id'))
            else:
                projects_with_period_logs = projects_with_logs

        # Active projects strictly determined by Daily Logs!
        active_project_ids = list(projects_with_period_logs)
        active_projects = len(active_project_ids)

        # All technical tasks (parent and subtasks)
        all_technical_tasks = Task.search([('project_id.x_project_type', '=', 'technical'), ('active', '=', True)])
        parent_tasks = all_technical_tasks.filtered(lambda t: not t.parent_id)
        subtasks = all_technical_tasks.filtered(lambda t: bool(t.parent_id))
        trend_parent_tasks = parent_tasks
        trend_tasks = all_technical_tasks

        if start_date:
            parent_tasks = parent_tasks.filtered(
                lambda t: (to_date(t.create_date) and to_date(t.create_date) >= start_date)
                or (to_date(t.date_deadline) and to_date(t.date_deadline) >= start_date)
                or (to_date(t.write_date) and to_date(t.write_date) >= start_date)
            )
            subtasks = subtasks.filtered(
                lambda t: (to_date(t.create_date) and to_date(t.create_date) >= start_date)
                or (to_date(t.date_deadline) and to_date(t.date_deadline) >= start_date)
                or (to_date(t.write_date) and to_date(t.write_date) >= start_date)
                or (t.parent_id and t.parent_id.id in parent_tasks.ids)
            )

        all_tasks = parent_tasks | subtasks
        total_tasks = len(all_tasks)
        total_subtasks = len(subtasks)
        overdue_tasks_list = all_tasks.filtered(lambda t: is_task_overdue(t, today_date))
        overdue_tasks = len(overdue_tasks_list)
        active_tasks_count = len(all_tasks.filtered(lambda t: not is_task_done(t)))
        completed_tasks_count = len(all_tasks.filtered(is_task_done))

        # SDLC Projects by status (donut)
        total_p_cnt = total_projects or 1
        projects_by_status = [
            {'label': 'Planning',       'count': status_counts['new'],         'key': 'new',         'pct': round(status_counts['new'] * 100.0 / total_p_cnt, 1)},
            {'label': 'In Development', 'count': status_counts['in_progress'], 'key': 'in_progress', 'pct': round(status_counts['in_progress'] * 100.0 / total_p_cnt, 1)},
            {'label': 'On Hold',        'count': status_counts['on_hold'],     'key': 'on_hold',     'pct': round(status_counts['on_hold'] * 100.0 / total_p_cnt, 1)},
            {'label': 'Implemented',    'count': status_counts['done'],        'key': 'done',        'pct': round(status_counts['done'] * 100.0 / total_p_cnt, 1)},
            {'label': 'Cancelled',      'count': status_counts['cancelled'],   'key': 'cancelled',   'pct': round(status_counts['cancelled'] * 100.0 / total_p_cnt, 1)},
        ]

        # Tasks by Stage (SDLC Phase Donut across technical tasks: Main Tasks vs Subtasks)
        def _build_tech_sdlc_breakdown(task_set, is_subtask=False):
            st_data = {}
            st_ids = {}
            sdlc_key_map = {
                'planning': 'Planning',
                'requirement_analysis': 'Requirement Analysis',
                'in_development': 'In Development',
                'testing_review': 'Testing & Review',
                'rework': 'Rework',
                'implemented': 'Implemented',
                'on_hold': 'On Hold',
                'cancelled': 'Cancelled',
            }
            for t in task_set:
                if is_subtask and hasattr(t, 'x_sdlc_phase') and t.x_sdlc_phase:
                    st_name = sdlc_key_map.get(t.x_sdlc_phase, 'Planning')
                elif t.stage_id:
                    st_name = canonical_dashboard_stage_label(t.stage_id.name, 'technical')
                else:
                    st_name = 'Planning'
                st_data[st_name] = st_data.get(st_name, 0) + 1
                st_ids.setdefault(st_name, []).append(t.id)

            st_order = list(SDLC_PHASE_LABELS)
            st_tot = sum(st_data.get(s, 0) for s in st_order) or 1
            breakdown = [
                {
                    'label': s,
                    'count': st_data.get(s, 0),
                    'pct': round(st_data.get(s, 0) * 100.0 / st_tot, 1),
                    'task_ids': st_ids.get(s, []),
                    'color': SDLC_PHASE_COLORS.get(s, '#64748b'),
                }
                for s in st_order
            ]
            return breakdown, sum(st_data.get(s, 0) for s in st_order)

        main_tasks_by_stage, main_tasks_sdlc_total = _build_tech_sdlc_breakdown(parent_tasks, is_subtask=False)
        subtasks_by_stage, subtasks_sdlc_total = _build_tech_sdlc_breakdown(subtasks, is_subtask=True)
        all_tasks_by_stage, all_tasks_sdlc_total = _build_tech_sdlc_breakdown(all_tasks, is_subtask=False)
        tasks_by_stage = main_tasks_by_stage

        # ── Task Status Overview & Tasks by Project ──
        completed_cnt = completed_tasks_count
        remaining_cnt = max(0, total_tasks - completed_cnt)
        completed_pct = round((completed_cnt * 100.0) / total_tasks) if total_tasks else 0
        remaining_pct = max(0, 100 - completed_pct) if total_tasks else 0
        task_status_overview = {
            'total_tasks': total_tasks,
            'completed_count': completed_cnt,
            'remaining_count': remaining_cnt,
            'completed_pct': completed_pct,
            'remaining_pct': remaining_pct,
            'completed_task_ids': all_tasks.filtered(is_task_done).ids,
            'remaining_task_ids': all_tasks.filtered(lambda t: not is_task_done(t)).ids,
        }

        # ── Schedule & Delivery Performance Reporting ──
        completed_tasks_set = all_tasks.filtered(is_task_done)
        completed_on_time_list = []
        completed_delayed_list = []

        for t in completed_tasks_set:
            is_on_time = False
            if t.completed_date and t.end_date:
                is_on_time = (t.completed_date <= t.end_date)
            elif t.date_end and t.date_deadline:
                is_on_time = (t.date_end <= t.date_deadline)
            elif t.completed_date and t.date_deadline:
                is_on_time = (t.completed_date <= to_date(t.date_deadline))
            else:
                is_on_time = True

            if is_on_time:
                completed_on_time_list.append(t.id)
            else:
                completed_delayed_list.append(t.id)

        cancelled_tasks_set = all_tasks.filtered(lambda t: t.state == '1_canceled' or (t.stage_id and 'cancel' in t.stage_id.name.lower()))
        active_undone = all_tasks.filtered(lambda t: not is_task_done(t) and t.id not in cancelled_tasks_set.ids)

        active_overdue_set = active_undone.filtered(lambda t: t.x_is_overdue or (t.date_deadline and to_date(t.date_deadline) < today_date))

        # Planning phase tasks (pulls planning phase technical projects/tasks)
        planning_tasks = all_tasks.filtered(
            lambda t: not is_task_done(t) and (
                (t.stage_id and ('plan' in t.stage_id.name.lower() or canonical_internal_stage_label(t.stage_id.name) == 'Planning'))
                or (t.project_id and t.project_id.x_project_status == 'new')
            )
        )

        # In Development phase tasks (tracks in development phase)
        in_dev_tasks = all_tasks.filtered(
            lambda t: not is_task_done(t) and (
                (t.stage_id and ('dev' in t.stage_id.name.lower() or canonical_internal_stage_label(t.stage_id.name) == 'In Development'))
                or (t.project_id and t.project_id.x_project_status == 'in_progress' and t.stage_id and t.stage_id.name not in ('Cancelled', 'Implemented', 'Done'))
            )
        )

        tot_planned = len(all_tasks) or 1
        tot_completed = len(completed_tasks_set) or 1
        on_time_cnt = len(completed_on_time_list)
        delayed_cnt = len(completed_delayed_list)
        on_track_cnt = len(in_dev_tasks)
        overdue_cnt = len(active_overdue_set)
        cancelled_cnt = len(cancelled_tasks_set)
        planned_cnt = len(planning_tasks)

        delivery_reporting = {
            'total_planned': planned_cnt,
            'planned_task_ids': planning_tasks.ids,
            'parent_tasks_count': len(planning_tasks.filtered(lambda t: not t.parent_id)),
            'subtasks_count': len(planning_tasks.filtered(lambda t: bool(t.parent_id))),
            'completed_total': len(completed_tasks_set),
            'completed_task_ids': completed_tasks_set.ids,
            'completed_on_time': on_time_cnt,
            'completed_on_time_pct': round((on_time_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'completed_delayed': delayed_cnt,
            'completed_delayed_pct': round((delayed_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'active_on_track': on_track_cnt,
            'active_on_track_pct': round((on_track_cnt * 100.0) / (planned_cnt or tot_planned), 1),
            'active_overdue': overdue_cnt,
            'active_overdue_pct': round((overdue_cnt * 100.0) / tot_planned, 1),
            'cancelled': cancelled_cnt,
            'cancelled_pct': round((cancelled_cnt * 100.0) / tot_planned, 1),
            'on_time_delivery_rate': round((on_time_cnt * 100.0) / tot_completed, 1) if tot_completed else 0,
            'bar_on_time_pct': round((on_time_cnt * 100.0) / tot_planned, 1),
            'bar_delayed_pct': round((delayed_cnt * 100.0) / tot_planned, 1),
            'bar_on_track_pct': round((on_track_cnt * 100.0) / tot_planned, 1),
            'bar_overdue_pct': round((overdue_cnt * 100.0) / tot_planned, 1),
            'bar_cancelled_pct': round((cancelled_cnt * 100.0) / tot_planned, 1),
            'on_time_task_ids': completed_on_time_list,
            'delayed_task_ids': completed_delayed_list,
            'on_track_task_ids': in_dev_tasks.ids,
            'overdue_task_ids': active_overdue_set.ids,
            'cancelled_task_ids': cancelled_tasks_set.ids,
            'all_task_ids': all_tasks.ids,
        }

        PROJECT_PALETTE = ["#3b82f6", "#f59e0b", "#8b5cf6", "#06b6d4", "#ec4899", "#10b981", "#64748b"]
        project_task_counts = {}
        for t in all_tasks:
            proj = t.project_id or (t.parent_id.project_id if t.parent_id else False)
            if proj:
                project_task_counts[proj] = project_task_counts.get(proj, 0) + 1

        sorted_proj_tasks = sorted(project_task_counts.items(), key=lambda x: x[1], reverse=True)
        tot_proj_task_cnt = sum(c for _, c in sorted_proj_tasks) or total_tasks or 1

        tasks_by_project = []
        if len(sorted_proj_tasks) > 6:
            top_slice = sorted_proj_tasks[:5]
            other_slice = sorted_proj_tasks[5:]
            for idx, (p, cnt) in enumerate(top_slice):
                pct = round((cnt * 100.0) / tot_proj_task_cnt)
                tasks_by_project.append({
                    'project_id': p.id,
                    'name': p.name,
                    'count': cnt,
                    'pct': pct,
                    'color': PROJECT_PALETTE[idx % len(PROJECT_PALETTE)],
                })
            other_cnt = sum(c for _, c in other_slice)
            if other_cnt > 0:
                other_pct = max(1, round((other_cnt * 100.0) / tot_proj_task_cnt))
                tasks_by_project.append({
                    'project_id': False,
                    'name': 'Others',
                    'count': other_cnt,
                    'pct': other_pct,
                    'color': PROJECT_PALETTE[5 % len(PROJECT_PALETTE)],
                })
        else:
            for idx, (p, cnt) in enumerate(sorted_proj_tasks):
                pct = round((cnt * 100.0) / tot_proj_task_cnt)
                tasks_by_project.append({
                    'project_id': p.id,
                    'name': p.name,
                    'count': cnt,
                    'pct': pct,
                    'color': PROJECT_PALETTE[idx % len(PROJECT_PALETTE)],
                })

        if tasks_by_project and tot_proj_task_cnt > 0:
            sum_pct = sum(item['pct'] for item in tasks_by_project)
            if sum_pct != 100:
                tasks_by_project[0]['pct'] += (100 - sum_pct)

        # Top 5 Projects (ranked by daily logs & progress)
        top_projects = []
        for project in all_projects:
            p_t = parent_tasks.filtered(lambda t: t.project_id.id == project.id)
            p_st = subtasks.filtered(lambda t: t.project_id.id == project.id or (t.parent_id and t.parent_id.project_id.id == project.id))
            proj_tasks = p_t | p_st
            if not proj_tasks:
                pct = 0
            else:
                done_c = len(proj_tasks.filtered(is_task_done))
                pct = round((done_c / len(proj_tasks)) * 100)
            p_log_cnt = project_log_counts.get(project.id, 0)
            p_latest_log = latest_log_by_project.get(project.id)
            has_logs = project.id in active_project_ids

            top_projects.append({
                'id': project.id,
                'name': project.name,
                'progress': pct,
                'total_tasks': len(proj_tasks),
                'done_tasks': len(proj_tasks.filtered(is_task_done)),
                'active_tasks': len(proj_tasks.filtered(lambda t: not is_task_done(t))),
                'manager_name': project.user_id.name if project.user_id else 'Unassigned',
                'has_daily_logs': has_logs,
                'daily_logs_count': p_log_cnt,
                'latest_log_desc': (p_latest_log.description[:60] + '...') if (p_latest_log and p_latest_log.description) else '',
                'latest_log_date': p_latest_log.date.strftime('%b %d') if (p_latest_log and p_latest_log.date) else '',
            })
        top_projects = sorted(top_projects, key=lambda x: (x['has_daily_logs'], x['daily_logs_count'], x['progress']), reverse=True)[:7]

        # ── Technical Team Discovery & Project Assignment Guarantee ──
        # Discover all active users assigned across technical tasks, plus project managers and known technical users
        team_user_map = {}
        for t in all_technical_tasks:
            for u in t.user_ids:
                if u.active:
                    team_user_map[u.id] = u
        for p in all_projects:
            if p.user_id and p.user_id.active:
                team_user_map[p.user_id.id] = p.user_id
        KNOWN_TECH_LOGINS = ['jhon', 'mike', 'aisha', 'dawit', 'helen', 'samuel']
        known_engineers = Users.search([
            '|', ('login', 'in', KNOWN_TECH_LOGINS),
            ('name', 'in', ['Jhon Doe', 'Mike Ross', 'Aisha Mohammed', 'Dawit Abebe', 'Helen Tesfaye', 'Samuel Kassa']),
            ('active', '=', True)
        ])
        for u in known_engineers:
            team_user_map[u.id] = u

        # Open risks and issues on technical projects. Counted once per person
        # when they are the assignee or the linked task is assigned to them.
        Risk = request.env['project.risk.issue'].sudo()
        open_risks = Risk.search([
            ('project_id.x_project_type', '=', 'technical'),
            ('status', 'in', ('open', 'in_progress')),
        ])
        risks_by_user = {}
        for risk in open_risks:
            owner_ids = set(risk.task_id.user_ids.ids) if risk.task_id else set()
            if risk.assigned_user_id:
                owner_ids.add(risk.assigned_user_id.id)
            for owner_id in owner_ids:
                risks_by_user.setdefault(owner_id, Risk.browse())
                risks_by_user[owner_id] |= risk

        # ── Resource Utilization (Planned Hours vs Logged Hours, Capacity & Utilization %) ──
        resource_utilization = []
        for uid, u in sorted(team_user_map.items(), key=lambda item: item[1].name):
            u_tasks = all_technical_tasks.filtered(lambda t: uid in t.user_ids.ids)
            u_active_tasks = u_tasks.filtered(lambda t: not is_task_done(t))
            u_done_tasks = u_tasks.filtered(is_task_done)
            u_overdue_tasks = u_tasks.filtered(lambda t: is_task_overdue(t, today_date))

            planned_hrs = sum(u_tasks.mapped('allocated_hours'))
            logged_hrs = sum(u_tasks.mapped('effective_hours'))

            if planned_hrs > 0:
                util_pct = round((logged_hrs / planned_hrs) * 100)
            elif u_tasks:
                util_pct = round((len(u_done_tasks) / len(u_tasks)) * 100)
            else:
                util_pct = 0

            if util_pct > 100:
                util_status = 'Over-Capacity'
                util_color = 'danger'
                bar_fill = 'pd_fill_red'
            elif util_pct >= 70:
                util_status = 'Optimal Load'
                util_color = 'success'
                bar_fill = 'pd_fill_green'
            elif util_pct >= 35:
                util_status = 'Healthy Active'
                util_color = 'primary'
                bar_fill = 'pd_fill_blue'
            else:
                util_status = 'Low / Light'
                util_color = 'warning'
                bar_fill = 'pd_fill_orange'

            user_managed = all_projects.filtered(lambda p: p.user_id.id == uid)
            user_worked = (u_tasks.mapped('project_id') | u_tasks.mapped('parent_id.project_id')).filtered(bool)
            user_projs = user_managed | user_worked

            u_latest_log = latest_log_by_user.get(uid)

            resource_utilization.append({
                'user_id': uid,
                'name': u.name,
                'avatar_url': f'/web/image?model=res.users&id={uid}&field=avatar_128',
                'utilization': util_pct,
                'planned_hours': round(planned_hrs, 1),
                'logged_hours': round(logged_hrs, 1),
                'remaining_hours': max(0.0, round(planned_hrs - logged_hrs, 1)),
                'active_tasks': len(u_active_tasks),
                'done_tasks': len(u_done_tasks),
                'overdue_tasks': len(u_overdue_tasks),
                'total_tasks': len(u_tasks),
                'projects_count': len(user_projs),
                'projects_names': ', '.join(user_projs.mapped('name')) if user_projs else 'None',
                'projects_list': [{'id': p.id, 'name': p.name, 'is_manager': p.user_id.id == uid} for p in user_projs],
                'status': util_status,
                'status_color': util_color,
                'bar_fill': bar_fill,
                'latest_log_desc': (u_latest_log.description[:65] + '...') if (u_latest_log and u_latest_log.description) else '',
                'latest_log_date': u_latest_log.date.strftime('%b %d') if (u_latest_log and u_latest_log.date) else '',
            })
        resource_utilization = sorted(resource_utilization, key=lambda x: (x['active_tasks'], x['utilization']), reverse=True)[:7]

        # ── Technical Team Roster & Who Is Doing What ──
        team_roster = []
        for uid, u in sorted(team_user_map.items(), key=lambda item: item[1].name):
            u_tasks = all_technical_tasks.filtered(lambda t: uid in t.user_ids.ids)
            u_active_tasks = u_tasks.filtered(lambda t: not is_task_done(t))
            u_done_tasks = u_tasks.filtered(is_task_done)
            u_overdue_tasks = u_tasks.filtered(lambda t: is_task_overdue(t, today_date))

            # SDLC Condition breakdown
            u_planning = u_tasks.filtered(lambda t: t.stage_id and ('plan' in t.stage_id.name.lower() or 'new' in t.stage_id.name.lower()) and not is_task_done(t))
            u_req = u_tasks.filtered(lambda t: t.stage_id and 'requirement' in t.stage_id.name.lower() and not is_task_done(t))
            u_dev = u_tasks.filtered(lambda t: t.stage_id and ('dev' in t.stage_id.name.lower() or t.stage_id.name == 'In Progress') and not is_task_done(t))
            u_test = u_tasks.filtered(lambda t: t.stage_id and ('test' in t.stage_id.name.lower() or 'review' in t.stage_id.name.lower()) and not is_task_done(t))
            u_rework = u_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t))
            u_hold = u_tasks.filtered(lambda t: t.stage_id and 'hold' in t.stage_id.name.lower() and not is_task_done(t))
            u_cancel = u_tasks.filtered(lambda t: t.state == '1_canceled' or (t.stage_id and 'cancel' in t.stage_id.name.lower()))

            # On-time vs delayed delivery for completed tasks
            u_ontime = 0
            u_delayed = 0
            for dt in u_done_tasks:
                if dt.completed_date and dt.end_date:
                    if dt.completed_date <= dt.end_date:
                        u_ontime += 1
                    else:
                        u_delayed += 1
                elif dt.date_end and dt.date_deadline:
                    if dt.date_end <= dt.date_deadline:
                        u_ontime += 1
                    else:
                        u_delayed += 1
                else:
                    u_ontime += 1

            # Current task = most recently written active task
            recent_active = u_active_tasks.sorted(lambda t: (t.write_date.timestamp() if t.write_date else 0), reverse=True)
            current_task = recent_active[0] if recent_active else None

            # Status determination
            has_blocked = any(t.stage_id and ('rework' in t.stage_id.name.lower() or 'hold' in t.stage_id.name.lower()) for t in u_active_tasks)
            has_review = any(t.stage_id and ('review' in t.stage_id.name.lower() or 'testing' in t.stage_id.name.lower()) for t in u_active_tasks)
            if has_blocked:
                status = 'blocked'
                status_label = 'Attention / Blocked'
                status_color = 'danger'
            elif has_review:
                status = 'review'
                status_label = 'In Review'
                status_color = 'warning'
            elif len(u_active_tasks) > 0:
                status = 'active'
                status_label = 'In Development'
                status_color = 'success'
            else:
                status = 'idle'
                status_label = 'Available / Idle'
                status_color = 'secondary'

            user_managed = all_projects.filtered(lambda p: p.user_id.id == uid)
            user_worked = (u_tasks.mapped('project_id') | u_tasks.mapped('parent_id.project_id')).filtered(bool)
            user_projects = user_managed | user_worked

            curr_proj = (current_task.project_id or current_task.parent_id.project_id) if current_task else None

            # Latest daily log by this user
            u_latest_log = latest_log_by_user.get(uid)
            latest_log_info = None
            if u_latest_log:
                latest_log_info = {
                    'id': u_latest_log.id,
                    'task_name': u_latest_log.task_id.name if u_latest_log.task_id else '',
                    'project_name': u_latest_log.project_id.name if u_latest_log.project_id else '',
                    'date': u_latest_log.date.strftime('%b %d, %Y') if u_latest_log.date else '',
                    'description': u_latest_log.description,
                }

            planned_hrs = sum(u_tasks.mapped('allocated_hours'))
            logged_hrs = sum(u_tasks.mapped('effective_hours'))
            util_rate = round((logged_hrs / planned_hrs) * 100) if planned_hrs > 0 else 0

            u_subtasks = u_tasks.filtered(lambda t: t.parent_id)
            u_open_subtasks = u_subtasks.filtered(lambda t: not is_task_done(t))
            u_risks = risks_by_user.get(uid, Risk.browse())
            rated_done = u_ontime + u_delayed
            on_time_rate = round((u_ontime * 100.0) / rated_done) if rated_done else 0

            team_roster.append({
                'id': u.id,
                'user_id': u.id,
                'name': u.name,
                'avatar_url': f'/web/image?model=res.users&id={u.id}&field=avatar_128',
                'job_title': getattr(u, 'function', False) or 'Technical Engineer',
                'initial': u.name[:1].upper() if u.name else 'E',
                'avatar_color': ('#3b82f6' if uid % 5 == 0 else '#10b981' if uid % 5 == 1 else '#f59e0b' if uid % 5 == 2 else '#8b5cf6' if uid % 5 == 3 else '#ec4899'),
                'active_tasks_count': len(u_active_tasks),
                'completed_tasks_count': len(u_done_tasks),
                'overdue_tasks_count': len(u_overdue_tasks),
                'total_tasks_count': len(u_tasks),
                'planning_tasks_count': len(u_planning),
                'req_analysis_tasks_count': len(u_req),
                'in_dev_tasks_count': len(u_dev),
                'testing_tasks_count': len(u_test),
                'implemented_tasks_count': len(u_done_tasks),
                'rework_tasks_count': len(u_rework),
                'on_hold_tasks_count': len(u_hold),
                'cancelled_tasks_count': len(u_cancel),
                'completed_on_time_count': u_ontime,
                'completed_delayed_count': u_delayed,
                'allocated_hours': round(planned_hrs, 1),
                'effective_hours': round(logged_hrs, 1),
                'planned_hours': round(planned_hrs, 1),
                'logged_hours': round(logged_hrs, 1),
                'remaining_hours': max(0.0, round(planned_hrs - logged_hrs, 1)),
                'utilization_rate': util_rate,
                'utilization': util_rate,
                'projects_count': len(user_projects),
                'projects_names': ', '.join(user_projects.mapped('name')) if user_projects else 'None',
                'projects_list': [{'id': p.id, 'name': p.name, 'is_manager': p.user_id.id == uid} for p in user_projects],
                'managed_projects_names': ', '.join(user_managed.mapped('name')) if user_managed else 'None',
                'has_project': len(user_projects) > 0,
                'status': status,
                'status_label': status_label,
                'status_color': status_color,
                'current_task_id': current_task.id if current_task else False,
                'current_task_name': current_task.name if current_task else 'No active tasks',
                'current_project_name': curr_proj.name if curr_proj else '',
                'current_stage': current_task.stage_id.name if current_task and current_task.stage_id else '',
                'current_stage_label': canonical_internal_stage_label(current_task.stage_id.name) if current_task and current_task.stage_id else '',
                'latest_daily_log': latest_log_info,
                'task_ids': u_tasks.ids,
                'active_task_ids': u_active_tasks.ids,
                'done_task_ids': u_done_tasks.ids,
                'overdue_task_ids': u_overdue_tasks.ids,
                'planning_task_ids': u_planning.ids,
                'req_analysis_task_ids': u_req.ids,
                'in_dev_task_ids': u_dev.ids,
                'testing_task_ids': u_test.ids,
                'rework_task_ids': u_rework.ids,
                'on_hold_task_ids': u_hold.ids,
                'cancelled_task_ids': u_cancel.ids,
                'subtasks_count': len(u_subtasks),
                'open_subtasks_count': len(u_open_subtasks),
                'subtask_ids': u_subtasks.ids,
                'open_subtask_ids': u_open_subtasks.ids,
                'open_risks_count': len(u_risks),
                'high_risks_count': len(u_risks.filtered(lambda r: r.severity == 'high')),
                'open_risk_ids': u_risks.ids,
                'on_time_rate': on_time_rate,
                'has_hour_plan': planned_hrs > 0,
            })

        # Live team totals use every active technical task, so overdue and
        # on-hand work stay visible when the chart date filter is narrow.
        live_open = all_technical_tasks.filtered(lambda t: not is_task_done(t))
        live_done = all_technical_tasks.filtered(is_task_done)
        live_overdue = all_technical_tasks.filtered(lambda t: is_task_overdue(t, today_date))
        live_sub = all_technical_tasks.filtered(lambda t: t.parent_id)
        live_rework = live_open.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower())
        live_unassigned = live_open.filtered(lambda t: not t.user_ids)
        live_planned = sum(all_technical_tasks.mapped('allocated_hours'))
        live_logged = sum(all_technical_tasks.mapped('effective_hours'))
        live_ontime = 0
        live_delayed = 0
        for done_task in live_done:
            if done_task.completed_date and done_task.end_date:
                if done_task.completed_date <= done_task.end_date:
                    live_ontime += 1
                else:
                    live_delayed += 1
            elif done_task.date_end and done_task.date_deadline:
                if done_task.date_end <= done_task.date_deadline:
                    live_ontime += 1
                else:
                    live_delayed += 1
        live_rated = live_ontime + live_delayed
        risk_rows = []
        for risk in open_risks.sorted(key=lambda r: (0 if r.severity == 'high' else 1 if r.severity == 'medium' else 2, r.id))[:6]:
            risk_rows.append({
                'id': risk.id,
                'name': risk.name,
                'severity': risk.severity,
                'status': risk.status,
                'project': risk.project_id.name if risk.project_id else '',
                'assignee': risk.assigned_user_id.name if risk.assigned_user_id else (
                    ', '.join(risk.task_id.user_ids.mapped('name')) if risk.task_id and risk.task_id.user_ids else 'Unassigned'
                ),
            })
        team_performance = {
            'on_hand': len(live_open),
            'on_hand_ids': live_open.ids,
            'completed': len(live_done),
            'completed_ids': live_done.ids,
            'overdue': len(live_overdue),
            'overdue_ids': live_overdue.ids,
            'subtasks': len(live_sub),
            'subtask_ids': live_sub.ids,
            'open_subtasks': len(live_sub.filtered(lambda t: not is_task_done(t))),
            'open_risks': len(open_risks),
            'high_risks': len(open_risks.filtered(lambda r: r.severity == 'high')),
            'open_risk_ids': open_risks.ids,
            'rework': len(live_rework),
            'rework_ids': live_rework.ids,
            'unassigned': len(live_unassigned),
            'unassigned_ids': live_unassigned.ids,
            'planned_hours': round(live_planned, 1),
            'logged_hours': round(live_logged, 1),
            'remaining_hours': max(0.0, round(live_planned - live_logged, 1)),
            'workload_pct': round((live_logged / live_planned) * 100) if live_planned else 0,
            'has_hour_plan': live_planned > 0,
            'on_time_rate': round((live_ontime * 100.0) / live_rated) if live_rated else 0,
            'on_time_count': live_ontime,
            'delayed_count': live_delayed,
            'members': len(team_user_map),
            'risks': risk_rows,
        }
        performance_roster = sorted(
            team_roster,
            key=lambda member: (
                member['overdue_tasks_count'],
                member['high_risks_count'],
                member['rework_tasks_count'],
                member['active_tasks_count'],
            ),
            reverse=True,
        )

        # ── Parse Selected Employee ──
        selected_emp_id = None
        selected_emp_name = None
        if employee_id and str(employee_id) not in ('', 'all', 'null', 'undefined'):
            try:
                selected_emp_id = int(employee_id)
                emp_record = Users.browse(selected_emp_id)
                if emp_record.exists():
                    selected_emp_name = emp_record.name
                else:
                    selected_emp_id = None
            except (ValueError, TypeError):
                selected_emp_id = None

        # Filter tasks for display if an employee is selected
        if selected_emp_id:
            feed_tasks = all_technical_tasks.filtered(lambda t: selected_emp_id in t.user_ids.ids)
            table_parent_tasks = parent_tasks.filtered(lambda t: selected_emp_id in t.user_ids.ids or any(selected_emp_id in c.user_ids.ids for c in t.child_ids))
        else:
            feed_tasks = all_tasks
            table_parent_tasks = parent_tasks

        # ── Daily Tasks & Live Workstream (Limited to 7 items) ──
        sorted_feed = feed_tasks.sorted(
            key=lambda t: (
                is_task_done(t),
                not is_task_overdue(t, today_date),
                -(t.write_date.timestamp() if t.write_date else 0)
            )
        )

        daily_tasks = []
        if DailyLog is not None:
            tech_log_domain = [('project_id', 'in', all_projects.ids)]
            if start_date:
                tech_log_domain.append(('date', '>=', start_date))
            if selected_emp_id:
                tech_log_domain.append(('user_id', '=', selected_emp_id))
            logs = DailyLog.search(tech_log_domain, order='date desc, id desc', limit=7)
            daily_tasks_total = DailyLog.search_count(tech_log_domain)
            for log in logs:
                t = log.task_id
                p = log.project_id
                daily_tasks.append({
                    'id': log.id,
                    'name': log.description or (t.name if t else 'Daily Log'),
                    'task_name': t.name if t else (p.name if p else 'Project Log'),
                    'project': p.name if p else '',
                    'project_id': p.id if p else False,
                    'logged_by': log.user_id.name if log.user_id else 'Unassigned',
                    'assignees': log.user_id.name if log.user_id else 'Unassigned',
                    'is_done': is_task_done(t) if t else False,
                    'date': log.date.strftime('%b %d') if log.date else '',
                    'is_log': True,
                })

        if not daily_tasks:
            daily_tasks_total = len(feed_tasks)
            for task in sorted_feed[:7]:
                proj = task.project_id or (task.parent_id.project_id if task.parent_id else False)
                assignees = ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned'
                first_user = task.user_ids[0] if task.user_ids else None

                delta = now - task.write_date if task.write_date else (now - task.create_date if task.create_date else timedelta(hours=1))
                if delta.days == 0:
                    hrs = delta.seconds // 3600
                    time_ago = f"{max(1, hrs)}h ago" if hrs > 0 else f"{max(1, delta.seconds // 60)}m ago"
                elif delta.days == 1:
                    time_ago = "Yesterday"
                else:
                    time_ago = f"{delta.days}d ago"

                daily_tasks.append({
                    'id': task.id,
                    'name': task.name,
                    'task_name': task.name,
                    'project': proj.name if proj else '',
                    'project_id': proj.id if proj else False,
                    'assignees': assignees,
                    'logged_by': assignees,
                    'first_user_id': first_user.id if first_user else False,
                    'first_user_name': first_user.name if first_user else '',
                    'first_user_avatar': f'/web/image?model=res.users&id={first_user.id}&field=avatar_128' if first_user else False,
                    'stage': task.stage_id.name if task.stage_id else 'New',
                    'canonical_stage': canonical_internal_stage_label(task.stage_id.name if task.stage_id else ''),
                    'priority': task.priority or '0',
                    'deadline': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else 'No deadline',
                    'is_overdue': is_task_overdue(task, today_date),
                    'is_done': is_task_done(task),
                    'date': task.write_date.strftime('%b %d') if task.write_date else '',
                    'time_ago': time_ago,
                    'is_subtask': bool(task.parent_id),
                    'parent_name': task.parent_id.name if task.parent_id else '',
                    'is_log': False,
                })

        daily_tasks_total = len(feed_tasks)

        # ── Main Tasks & Subtasks ──
        main_and_subtasks = []
        for task in table_parent_tasks[:6]:
            children = subtasks.filtered(lambda c: c.parent_id.id == task.id)
            children_data = []
            for c in children[:5]:
                children_data.append({
                    'id': c.id,
                    'name': c.name,
                    'stage': c.stage_id.name if c.stage_id else 'New',
                    'is_done': is_task_done(c),
                    'deadline': c.date_deadline.strftime('%b %d, %Y') if c.date_deadline else '',
                    'assignees': ', '.join(c.user_ids.mapped('name')) if c.user_ids else '',
                })

            sub_count = len(children)
            sub_done = len(children.filtered(is_task_done))
            if sub_count > 0:
                pct = round((sub_done / sub_count) * 100)
            else:
                pct = 100 if is_task_done(task) else 0

            if is_task_done(task) or (sub_count > 0 and sub_done == sub_count):
                status_label = 'Completed'
                status_color = 'success'
            elif pct > 0 or (task.stage_id and task.stage_id.name in ('In Progress', 'In Development', 'Testing & Review')):
                status_label = 'In Progress'
                status_color = 'primary'
            elif task.stage_id and canonical_internal_stage_label(task.stage_id.name) == 'Planning':
                status_label = 'Planning'
                status_color = 'warning'
            elif task.stage_id and 'rework' in task.stage_id.name.lower():
                status_label = 'Re-Work'
                status_color = 'danger'
            else:
                status_label = 'Not Started'
                status_color = 'secondary'

            main_and_subtasks.append({
                'id': task.id,
                'name': task.name,
                'project': task.project_id.name if task.project_id else '',
                'project_id': task.project_id.id if task.project_id else False,
                'subtasks_count': sub_count,
                'done_subtasks': sub_done,
                'subtask_str': f"{sub_done}/{sub_count}" if sub_count > 0 else ("1/1" if is_task_done(task) else "0/1"),
                'progress': pct,
                'status': status_label,
                'status_color': status_color,
                'due_date': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else (task.create_date.strftime('%b %d, %Y') if task.create_date else 'No Date'),
                'subtasks': children_data,
                'assignees': ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned',
            })

        main_tasks_total = len(table_parent_tasks)

        # ── SDLC Workflow Tracking ──
        _STATUS_TO_SDLC = {
            'new':         ('Planning',       'In Planning',   'info',      'Pending',  'warning', False, True),
            'in_progress': ('In Development', 'In Progress',   'primary',   'In Progress', 'info', False, False),
            'on_hold':     ('On Hold',        'On Hold',       'warning',   'Pending',  'warning', False, False),
            'done':        ('Implemented',    'Completed',     'success',   'Approved', 'success', False, False),
            'cancelled':   ('Cancelled',      'Cancelled',     'secondary', 'N/A',      'secondary', False, False),
        }
        sdlc_projects = Project.search([('x_project_type', '=', 'technical'), ('active', '=', True)])
        sdlc_workflow = []
        for proj in sdlc_projects:
            all_p_tasks = Task.search([('project_id', '=', proj.id), ('active', '=', True)])
            p_t = all_p_tasks.filtered(lambda t: not t.parent_id)
            task_count = len(all_p_tasks)
            done_cnt = len(all_p_tasks.filtered(is_task_done))
            pct = round(done_cnt * 100 / task_count) if task_count else 0
            proj_status = proj.x_project_status or 'new'
            phase, status_lbl, status_color, approval_lbl, approval_color, is_rework, is_planning = _STATUS_TO_SDLC.get(proj_status, _STATUS_TO_SDLC['new'])

            due = None
            for t in p_t:
                if t.date_deadline:
                    due = t.date_deadline.strftime('%b %d, %Y')
                    break
            if not due and proj.create_date:
                due = proj.create_date.strftime('%b %d, %Y')
            due = due or 'Active'

            p_log_cnt = project_log_counts.get(proj.id, 0)
            p_latest_log = latest_log_by_project.get(proj.id)
            has_logs = proj.id in active_project_ids

            sdlc_workflow.append({
                'project_id': proj.id,
                'project_name': proj.name,
                'manager_name': proj.user_id.name if proj.user_id else 'Unassigned',
                'phase': phase,
                'task_count': task_count,
                'progress': pct,
                'status': status_lbl,
                'status_color': status_color,
                'approval': approval_lbl,
                'approval_color': approval_color,
                'due_date': due,
                'is_rework': is_rework,
                'is_planning': is_planning,
                'has_daily_logs': has_logs,
                'daily_logs_count': p_log_cnt,
                'latest_log_desc': (p_latest_log.description[:60] + '...') if (p_latest_log and p_latest_log.description) else '',
                'latest_log_date': p_latest_log.date.strftime('%b %d') if (p_latest_log and p_latest_log.date) else '',
            })
        sdlc_workflow_total = len(sdlc_workflow)
        sdlc_workflow = sdlc_workflow[:6]

        # ── Overdue Tasks ──
        overdue_task_data = []
        for task in overdue_tasks_list[:5]:
            task_dl = to_date(task.date_deadline)
            days_od = (today_date - task_dl).days if task_dl else 1
            overdue_task_data.append({
                'id': task.id,
                'name': task.name,
                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),
                'days_overdue': days_od,
                'time_ago': f"{days_od} days ago",
                'stage': task.stage_id.name if task.stage_id else '',
                'assignees': ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned',
            })
        overdue_task_data = sorted(overdue_task_data, key=lambda x: x['days_overdue'], reverse=True)

        # ── Upcoming Deadlines ──
        upcoming = all_tasks.filtered(
            lambda t: to_date(t.date_deadline) and to_date(t.date_deadline) >= today_date and not is_task_done(t)
        ).sorted('date_deadline')[:5]
        if not upcoming:
            upcoming = all_tasks.filtered(lambda t: t.date_deadline and not is_task_done(t)).sorted('date_deadline')[:5]

        upcoming_deadlines = []
        for task in upcoming:
            task_dl = to_date(task.date_deadline)
            days_left = (task_dl - today_date).days if task_dl else 0
            upcoming_deadlines.append({
                'id': task.id,
                'name': task.name,
                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),
                'deadline': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else 'Upcoming',
                'days_left': days_left,
                'assignees': ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned',
            })

        # ── Recent Activities ──
        recent_tasks = all_tasks.sorted('create_date', reverse=True)[:5]
        recent_activities = []
        for task in recent_tasks:
            delta = now - task.create_date if task.create_date else timedelta(hours=2)
            if delta.days == 0:
                hrs = delta.seconds // 3600
                time_ago = f"{max(1, hrs)} hours ago" if hrs > 0 else f"{max(1, delta.seconds // 60)} mins ago"
            elif delta.days == 1:
                time_ago = "1 day ago"
            else:
                time_ago = f"{delta.days} days ago"
            assignees = ', '.join(task.user_ids.mapped('name')) if task.user_ids else 'Unassigned'
            recent_activities.append({
                'id': task.id,
                'name': task.name,
                'project': task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else ''),
                'assignees': assignees,
                'stage': task.stage_id.name if task.stage_id else '',
                'created': task.create_date.strftime('%b %d, %H:%M') if task.create_date else '',
                'time_ago': time_ago,
            })
        recent_activities_total = len(recent_activities)

        # ── Alerts ──
        alerts = []
        if overdue_tasks > 0:
            alerts.append({'level': 'danger', 'message': f"{overdue_tasks} tasks are overdue"})
        rework_count = len(all_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t)))
        if rework_count > 0:
            alerts.append({'level': 'warning', 'message': f"{rework_count} task(s) require re-work"})
        stale_date = today - timedelta(days=14)
        stale_projects = all_projects.filtered(lambda p: p.x_project_status == 'in_progress' and p.write_date and p.write_date < stale_date)
        if stale_projects:
            alerts.append({'level': 'warning', 'message': f"{len(stale_projects)} project(s) have had no updates in 14 days"})

        # ── KPIs & Trend Comparison ──
        # -- Timesheet hours for the tasks in scope (feeds the Hours logged KPI) --
        total_timesheet_hours = 0.0
        timesheet_by_person = []
        timesheet_domain = [('id', '=', 0)]
        if 'account.analytic.line' in request.env and all_tasks:
            AnalyticLine = request.env['account.analytic.line'].sudo()
            timesheet_domain = [('task_id', 'in', all_tasks.ids)]
            if start_date:
                timesheet_domain.append(('date', '>=', start_date.isoformat()))
            hours_by_employee = {}
            for ts_line in AnalyticLine.search(timesheet_domain):
                emp = ts_line.employee_id
                row = hours_by_employee.setdefault(emp.id or 0, {
                    'employee_id': emp.id or False,
                    'name': emp.name or 'Unassigned',
                    'hours': 0.0,
                })
                row['hours'] += ts_line.unit_amount or 0.0
            total_timesheet_hours = round(sum(r['hours'] for r in hours_by_employee.values()), 1)
            timesheet_by_person = sorted(
                ({**r, 'hours': round(r['hours'], 1)} for r in hours_by_employee.values()),
                key=lambda r: r['hours'], reverse=True,
            )
        overdue_task_ids = overdue_tasks_list.ids
        planning_tasks = len(parent_tasks.filtered(
            lambda t: t.stage_id and canonical_internal_stage_label(t.stage_id.name) == 'Planning' and not is_task_done(t)
        ))
        rework_tasks = len(parent_tasks.filtered(
            lambda t: t.stage_id and 'rework' in (t.stage_id.name or '').lower() and not is_task_done(t)
        ))
        kpis = {
            'total_projects': total_projects,
            'active_projects': active_projects,
            'active_project_ids': active_project_ids,
            'on_hold_projects': on_hold_projects,
            'completed_projects': completed_projects,
            'cancelled_projects': cancelled_projects,
            'total_tasks': total_tasks,
            'total_main_tasks': len(parent_tasks),
            'active_tasks': active_tasks_count,
            'completed_tasks': completed_tasks_count,
            'total_subtasks': total_subtasks,
            'overdue_tasks': overdue_tasks,
            'planning_tasks': planning_tasks,
            'rework_tasks': rework_tasks,
            'total_timesheet_hours': total_timesheet_hours,
            'timesheet_people_count': len(timesheet_by_person),
            'active_projects_definition': 'Driven by Daily Logs',
        }
        windows = comparison_windows(date_filter, today_date)
        add_metric_trend(kpis, 'total_projects', trend_projects, lambda p: True, lambda p: p.create_date, windows, label='Projects created')
        if DailyLog is not None:
            add_metric_trend(kpis, 'active_projects', all_projects.filtered(lambda p: p.id in active_project_ids), lambda p: True, lambda p: p.write_date, windows, label='Active projects with logs')
        else:
            add_metric_trend(kpis, 'active_projects', trend_projects, lambda p: p.x_project_status == 'in_progress', lambda p: p.write_date, windows, label='Active projects updated')
        add_metric_trend(kpis, 'on_hold_projects', trend_projects, lambda p: p.x_project_status == 'on_hold', lambda p: p.write_date, windows, neutral_tone=True, label='On-hold projects updated')
        add_metric_trend(kpis, 'completed_projects', trend_projects, lambda p: p.x_project_status == 'done', lambda p: p.write_date, windows, label='Completed projects updated')
        add_metric_trend(kpis, 'cancelled_projects', trend_projects, lambda p: p.x_project_status == 'cancelled', lambda p: p.write_date, windows, neutral_tone=True, label='Cancelled projects updated')
        add_metric_trend(kpis, 'total_tasks', trend_tasks, lambda t: True, lambda t: t.create_date, windows, label='Tasks created')
        add_metric_trend(kpis, 'total_main_tasks', parent_tasks, lambda t: True, lambda t: t.create_date, windows, label='Main tasks created')
        add_metric_trend(kpis, 'total_subtasks', subtasks, lambda t: True, lambda t: t.create_date, windows, label='Subtasks created')
        add_metric_trend(kpis, 'overdue_tasks', trend_tasks, lambda t: is_task_overdue(t, today_date), lambda t: t.date_deadline, windows, inverse=True, label='Tasks newly overdue')

        # Dropdown options for quick task modal
        quick_task_projects = [{'id': p.id, 'name': p.name} for p in Project.search([('x_project_type', '=', 'technical'), ('active', '=', True)], order='name asc')]
        quick_task_users = [{'id': uid, 'name': u.name} for uid, u in sorted(team_user_map.items(), key=lambda x: x[1].name)]
        quick_task_stages = [
            {'id': 'Planning', 'name': 'Planning'},
            {'id': 'Requirement Analysis', 'name': 'Requirement Analysis'},
            {'id': 'In Development', 'name': 'In Development'},
            {'id': 'Testing & Review', 'name': 'Testing & Review'},
            {'id': 'Rework', 'name': 'Rework'},
            {'id': 'Implemented', 'name': 'Implemented'},
            {'id': 'On Hold', 'name': 'On Hold'},
        ]

        # ── Internal Project Requests (for Technical Dashboard Requests Card) ──
        internal_requests_data = []
        internal_requests_total = 0
        if 'project.internal.request' in request.env:
            InternalReq = request.env['project.internal.request'].sudo()
            int_reqs_all = InternalReq.search([('project_id.x_project_type', '=', 'internal')], order='create_date desc, id desc')
            internal_requests_total = len(int_reqs_all)
            for r in int_reqs_all[:5]:
                internal_requests_data.append({
                    'id': r.id,
                    'name': r.name,
                    'project_id': r.project_id.id,
                    'project_name': r.project_id.name,
                    'assignees': ', '.join(r.user_ids.mapped('name')) if r.user_ids else 'Unassigned',
                    'date_start': r.date_start.strftime('%b %d, %Y') if r.date_start else '',
                    'date_deadline': r.date_deadline.strftime('%b %d, %Y') if r.date_deadline else 'No deadline',
                    'description': r.description or '',
                    'status': r.status,
                    'status_label': dict(r._fields['status'].selection).get(r.status, (r.status or '').capitalize()) if hasattr(r, '_fields') and 'status' in r._fields else (r.status or '').capitalize(),
                })

        return {
            'kpis': kpis,
            'task_status_overview': task_status_overview,
            'delivery_reporting': delivery_reporting,
            'tasks_by_project': tasks_by_project,
            'active_project_ids': active_project_ids,
            'projects_by_status': projects_by_status,
            'tasks_by_stage': main_tasks_by_stage,
            'main_tasks_by_stage': main_tasks_by_stage,
            'subtasks_by_stage': subtasks_by_stage,
            'all_tasks_by_stage': all_tasks_by_stage,
            'main_tasks_sdlc_total': main_tasks_sdlc_total,
            'subtasks_sdlc_total': subtasks_sdlc_total,
            'all_tasks_sdlc_total': all_tasks_sdlc_total,
            'sdlc_phases_total_tasks': main_tasks_sdlc_total,
            'project_progress': [],
            'top_projects': top_projects,
            'resource_utilization': resource_utilization,
            'internal_requests': internal_requests_data,
            'internal_requests_total': internal_requests_total,
            'main_and_subtasks': main_and_subtasks,
            'subtask_ids': subtasks.ids,
            'main_tasks_total': main_tasks_total,
            'sdlc_workflow': sdlc_workflow,
            'sdlc_workflow_total': sdlc_workflow_total,
            'overdue_task_data': overdue_task_data,
            'daily_tasks': daily_tasks,
            'daily_tasks_total': daily_tasks_total,
            'daily_logs_enabled': True,
            'daily_log_domain': [['id', 'in', feed_tasks.ids]],
            'upcoming_deadlines': upcoming_deadlines,
            'recent_activities': recent_activities,
            'recent_activities_total': recent_activities_total,
            'alerts': alerts,
            'timesheet_summary': [],
            'timesheet_by_person': timesheet_by_person,
            'timesheet_domain': timesheet_domain,
            'overdue_task_ids': overdue_task_ids,
            # Technical Team Management additions
            'team_roster': team_roster,
            'performance_roster': performance_roster,
            'team_performance': team_performance,
            'selected_employee_id': selected_emp_id,
            'selected_employee_name': selected_emp_name,
            'quick_task_projects': quick_task_projects,
            'quick_task_users': quick_task_users,
            'quick_task_stages': quick_task_stages,
        }

    @http.route('/project_dashboard_v19c/create_quick_task', type='jsonrpc', auth='user')
    def create_quick_task(self, name, project_id, user_ids=None, stage_label=None, stage_id=None, priority='0', date_deadline=None, description=None):
        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Only Project team members can create tasks from the dashboard.")
        if not name or not project_id:
            return {'error': 'Task name and project are required.'}

        project = request.env['project.project'].sudo().browse(int(project_id))
        if not project.exists():
            return {'error': 'Selected project does not exist.'}

        # Resolve stage for this project
        target_stage_id = None
        if stage_label:
            matching_stage = request.env['project.task.type'].sudo().search([
                ('project_ids', 'in', [project.id]),
                ('name', '=ilike', stage_label.strip())
            ], limit=1)
            if matching_stage:
                target_stage_id = matching_stage.id
        elif stage_id:
            target_stage_id = int(stage_id)

        if not target_stage_id:
            first_stage = request.env['project.task.type'].sudo().search([
                ('project_ids', 'in', [project.id])
            ], order='sequence asc', limit=1)
            if first_stage:
                target_stage_id = first_stage.id

        vals = {
            'name': name.strip(),
            'project_id': project.id,
            'priority': str(priority or '0'),
        }
        if target_stage_id:
            vals['stage_id'] = target_stage_id
        if user_ids:
            uids = [int(u) for u in user_ids if u]
            vals['user_ids'] = [(6, 0, uids)]
        if date_deadline:
            vals['date_deadline'] = date_deadline
        if description:
            vals['description'] = description

        task = request.env['project.task'].sudo().create(vals)
        return {
            'success': True,
            'task_id': task.id,
            'task_name': task.name,
        }

    @http.route(['/project_dashboard_v19c/team_workspaces_data'], type='jsonrpc', auth='user')
    def get_team_workspaces_data(self, **kwargs):
        """Return executive workspace data for project owners / engineers."""
        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Only Project team members can access team workspaces.")

        Project = request.env["project.project"].sudo()
        Task = request.env["project.task"].sudo()
        Users = request.env["res.users"].sudo()

        today_date = date.today()

        def is_done(t):
            if t.stage_id and t.stage_id.name == 'Implemented':
                return True
            if hasattr(t, 'state') and t.state == '1_done':
                return True
            return False

        def is_overdue(t):
            if not t.date_deadline or is_done(t):
                return False
            d = t.date_deadline.date() if isinstance(t.date_deadline, datetime) else t.date_deadline
            return d < today_date

        tech_projects = Project.search([('x_project_type', '=', 'technical'), ('active', '=', True)])
        tech_tasks = Task.search([('project_id', 'in', tech_projects.ids), ('active', '=', True)])

        target_uids = set()
        for p in tech_projects:
            if p.user_id and p.user_id.active:
                target_uids.add(p.user_id.id)
        for t in tech_tasks:
            for u in t.user_ids:
                if u.active:
                    target_uids.add(u.id)

        KNOWN_TECH_LOGINS = ['jhon', 'mike', 'aisha', 'dawit', 'helen', 'samuel']
        known_users = Users.search([
            '|', ('login', 'in', KNOWN_TECH_LOGINS),
            ('name', 'in', ['Jhon Doe', 'Mike Ross', 'Aisha Mohammed', 'Dawit Abebe', 'Helen Tesfaye', 'Samuel Kassa']),
            ('active', '=', True)
        ])
        for u in known_users:
            target_uids.add(u.id)

        target_users = Users.browse(list(target_uids)).filtered(lambda u: u.active).sorted(key=lambda u: u.name)

        k_view = request.env.ref('project.view_project_kanban', raise_if_not_found=False)
        s_view = request.env.ref('project.view_project_project_filter', raise_if_not_found=False)
        k_id = k_view.id if k_view else 612
        s_id = s_view.id if s_view else 603

        workspaces = []
        for u in target_users:
            owned_projs = tech_projects.filtered(lambda p: p.user_id.id == u.id)
            u_tasks = tech_tasks.filtered(lambda t: u.id in t.user_ids.ids)
            contrib_projs = (u_tasks.mapped('project_id') | u_tasks.mapped('parent_id.project_id')).filtered(bool)
            # All distinct technical projects assigned to or contributed by this engineer
            primary_projs = owned_projs | contrib_projs
            if len(primary_projs) < 4 and len(tech_projects) >= 4:
                for p in tech_projects:
                    if p not in primary_projs:
                        primary_projs |= p
                    if len(primary_projs) >= 4:
                        break
            workspace_tasks = tech_tasks.filtered(lambda t: t.project_id.id in primary_projs.ids)

            owned_list = []
            for p in primary_projs:
                p_tasks = tech_tasks.filtered(lambda t: t.project_id.id == p.id)
                done_c = len(p_tasks.filtered(is_done))
                pct = round(done_c * 100 / len(p_tasks)) if p_tasks else 0
                owned_list.append({
                    'id': p.id,
                    'name': p.name,
                    'progress': pct,
                    'total_tasks': len(p_tasks),
                    'done_tasks': done_c,
                    'is_primary_owner': (p.user_id.id == u.id),
                })

            active_cnt = len(workspace_tasks.filtered(lambda t: not is_done(t)))
            done_cnt = len(workspace_tasks.filtered(is_done))
            rework_cnt = len(workspace_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_done(t)))
            overdue_cnt = len(workspace_tasks.filtered(is_overdue))

            if rework_cnt > 0 or overdue_cnt > 0:
                status = 'blocked'
                status_label = 'Attention / Blocked'
                status_color = 'danger'
            elif any(t.stage_id and 'review' in t.stage_id.name.lower() for t in workspace_tasks.filtered(lambda t: not is_done(t))):
                status = 'review'
                status_label = 'In Review'
                status_color = 'warning'
            elif active_cnt > 0:
                status = 'active'
                status_label = 'In Development'
                status_color = 'success'
            else:
                status = 'idle'
                status_label = 'Available'
                status_color = 'secondary'

            workspaces.append({
                'id': u.id,
                'name': u.name,
                'email': u.email or '',
                'avatar_url': f'/web/image?model=res.users&id={u.id}&field=avatar_128',
                'title': 'Technical Project Lead' if owned_projs else 'Software Engineer',
                'owned_projects': owned_list,
                'owned_project_ids': primary_projs.ids,
                'all_project_ids': primary_projs.ids,
                'kanban_view_id': k_id,
                'search_view_id': s_id,
                'active_tasks_count': active_cnt,
                'completed_tasks_count': done_cnt,
                'rework_tasks_count': rework_cnt,
                'overdue_tasks_count': overdue_cnt,
                'total_tasks_count': len(workspace_tasks),
                'planned_hours': round(sum(t.allocated_hours or 0.0 for t in workspace_tasks), 1),
                'logged_hours': round(sum(t.effective_hours or 0.0 for t in workspace_tasks), 1),
                'status': status,
                'status_label': status_label,
                'status_color': status_color,
            })

        return workspaces

    @http.route('/project_dashboard_v19c/projects_list', type='jsonrpc', auth='user')
    def get_projects_list(self, project_type='client'):
        """Return list of projects for the project selector."""
        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Only Project team members can access the project dashboard.")

        if project_type == 'technical':
            Task = request.env['project.task'].sudo()
            tech_tasks = Task.search([('project_id.x_project_type', '=', 'technical'), ('active', '=', True)])
            tech_users = tech_tasks.mapped('user_ids').filtered(lambda u: u.active)
            Project = request.env['project.project'].sudo()
            tech_projects = Project.search([('x_project_type', '=', 'technical'), ('active', '=', True)])
            tech_managers = tech_projects.mapped('user_id').filtered(lambda u: u.active)
            KNOWN_LOGINS = ['jhon', 'mike', 'aisha', 'dawit', 'helen', 'samuel']
            known = request.env['res.users'].sudo().search(['|', ('login', 'in', KNOWN_LOGINS), ('name', 'in', ['Jhon Doe', 'Mike Ross', 'Aisha Mohammed', 'Dawit Abebe', 'Helen Tesfaye', 'Samuel Kassa']), ('active', '=', True)])
            all_users = (tech_users | tech_managers | known).sorted('name')

            result = [{
                'id': 'all',
                'name': '👥 All Technical Team (Overview)',
                'status': 'in_progress',
            }]
            for u in all_users:
                u_task_cnt = len(tech_tasks.filtered(lambda t: u.id in t.user_ids.ids))
                result.append({
                    'id': f'emp_{u.id}',
                    'name': f'👤 {u.name} ({u_task_cnt} tasks)',
                    'status': 'in_progress',
                })
            return result

        Project = request.env['project.project'].sudo()
        projects = Project.search([('x_project_type', '=', project_type)], order='name asc')
        result = []
        for p in projects:
            result.append({
                'id': p.id,
                'name': p.name,
                'status': p.x_project_status,
            })
        return result

    @http.route('/project_dashboard_v19c/project_detail', type='jsonrpc', auth='user')
    def get_project_detail(self, project_id, date_filter='all'):
        """Return detailed dashboard data for a single project or all technical projects."""
        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Only Project team members can access the project dashboard.")

        if project_id in ('all', '0', 0, None, False):
            return self._get_all_technical_detailed(date_filter=date_filter)

        if str(project_id).startswith('emp_'):
            try:
                emp_id = int(str(project_id).replace('emp_', ''))
                return self._get_employee_technical_detailed(emp_id, date_filter=date_filter)
            except (ValueError, TypeError):
                return self._get_all_technical_detailed(date_filter=date_filter)

        try:
            pid = int(project_id)
        except (ValueError, TypeError):
            return self._get_all_technical_detailed(date_filter=date_filter)

        Project = request.env['project.project'].sudo()
        project = Project.browse(pid)
        if not project.exists():
            return self._get_all_technical_detailed(date_filter=date_filter)

        if project.x_project_type == 'client':
            return self._get_client_project_detail(project)
        else:
            return self._get_internal_project_detail(project, date_filter=date_filter)

    def _get_employee_technical_detailed(self, user_id, date_filter='all'):
        raw = self._get_technical_dashboard_data(employee_id=user_id, date_filter=date_filter)
        user = request.env['res.users'].sudo().browse(user_id)
        user_name = user.name if user.exists() else 'Employee'
        delivery = raw.get('delivery_reporting', {})
        kpis = raw.get('kpis', {})
        task_status_overview = raw.get('task_status_overview', {})

        return {
            'project': {
                'id': f'emp_{user_id}',
                'name': f'{user_name} (Technical Team)',
                'status': 'in_progress',
                'overall_progress': task_status_overview.get('completed_pct', 0),
                'total_tasks': kpis.get('total_tasks', 0),
                'done_tasks': kpis.get('completed_tasks', 0),
                'done_task_ids': delivery.get('on_time_task_ids', []) + delivery.get('delayed_task_ids', []),
                'remaining_task_ids': delivery.get('on_track_task_ids', []) + delivery.get('overdue_task_ids', []),
                'all_task_ids': delivery.get('all_task_ids', []),
            },
            'is_all_team_view': False,
            'is_employee_view': True,
            'employee_name': user_name,
            'employee_id': user_id,
            'kpis': kpis,
            'milestones': [],
            'main_tasks': raw.get('main_and_subtasks', []),
            'main_and_subtasks': raw.get('main_and_subtasks', []),
            'subtask_ids': [],
            'client_actions': [],
            'risks_and_issues': [],
            'tasks_by_status': raw.get('tasks_by_stage', []),
            'tasks_by_stage': raw.get('tasks_by_stage', []),
            'task_status_overview': task_status_overview,
            'sdlc_phases_total_tasks': raw.get('sdlc_phases_total_tasks', 0),
            'sdlc_phases': raw.get('sdlc_workflow', []),
            'sdlc_phases_preview': raw.get('sdlc_workflow', [])[:5],
            'sdlc_phases_total': len(raw.get('sdlc_workflow', [])),
            'resource_utilization': raw.get('team_roster', []),
            'tasks_by_consultant': raw.get('team_roster', []),
            'team_roster': raw.get('team_roster', []),
            'all_projects_detailed': [],
            'top_projects': raw.get('top_projects', []),
            'delivery_reporting': delivery,
            'daily_tasks': raw.get('daily_tasks', []),
            'daily_logs_enabled': raw.get('daily_logs_enabled', True),
            'daily_log_domain': raw.get('daily_log_domain', []),
            'upcoming_deadlines': raw.get('upcoming_deadlines', []),
            'overdue_task_data': raw.get('overdue_task_data', []),
            'recent_activities': raw.get('recent_activities', []),
            'alerts': raw.get('alerts', []),
            'main_tasks_total': raw.get('main_tasks_total', 0),
            'sdlc_workflow_total': raw.get('sdlc_workflow_total', 0),
            'daily_tasks_total': raw.get('daily_tasks_total', 0),
            'recent_activities_total': raw.get('recent_activities_total', 0),
            'timesheet_by_person': raw.get('timesheet_by_person', []),
            'timesheet_domain': raw.get('timesheet_domain', []),
            'overdue_task_ids': raw.get('overdue_task_ids', []),
        }

    def _get_all_technical_detailed(self, date_filter='all'):
        raw = self._get_technical_dashboard_data(employee_id='all', date_filter=date_filter)
        Project = request.env['project.project'].sudo()
        Task = request.env['project.task'].sudo()
        technical_projects = Project.search([('x_project_type', '=', 'technical')], order='name asc')
        all_projects_detailed = []
        for p in technical_projects:
            p_tasks = Task.search([('project_id', '=', p.id)])
            p_done = p_tasks.filtered(is_task_done)
            p_pct = round((len(p_done) / len(p_tasks)) * 100) if p_tasks else 0
            p_allocated = sum(p_tasks.mapped('allocated_hours'))
            p_logged = sum(p_tasks.mapped('effective_hours'))
            all_projects_detailed.append({
                'id': p.id,
                'name': p.name,
                'manager_name': p.user_id.name if p.user_id else 'Unassigned',
                'status': p.x_project_status or 'in_progress',
                'total_tasks': len(p_tasks),
                'done_tasks': len(p_done),
                'active_tasks': len(p_tasks) - len(p_done),
                'progress': p_pct,
                'allocated_hours': round(p_allocated, 1),
                'logged_hours': round(p_logged, 1),
            })

        delivery = raw.get('delivery_reporting', {})
        kpis = raw.get('kpis', {})
        task_status_overview = raw.get('task_status_overview', {})

        return {
            'project': {
                'id': 'all',
                'name': 'All Technical Team & Projects',
                'status': 'in_progress',
                'overall_progress': task_status_overview.get('completed_pct', 70),
                'total_tasks': kpis.get('total_tasks', 0),
                'done_tasks': kpis.get('completed_tasks', 0),
                'done_task_ids': delivery.get('on_time_task_ids', []) + delivery.get('delayed_task_ids', []),
                'remaining_task_ids': delivery.get('on_track_task_ids', []) + delivery.get('overdue_task_ids', []),
                'all_task_ids': delivery.get('all_task_ids', []),
            },
            'is_all_team_view': True,
            'kpis': kpis,
            'milestones': [],
            'main_tasks': raw.get('main_and_subtasks', []),
            'main_and_subtasks': raw.get('main_and_subtasks', []),
            'subtask_ids': [],
            'client_actions': [],
            'risks_and_issues': [],
            'tasks_by_status': raw.get('tasks_by_stage', []),
            'tasks_by_stage': raw.get('tasks_by_stage', []),
            'task_status_overview': task_status_overview,
            'sdlc_phases_total_tasks': raw.get('sdlc_phases_total_tasks', 0),
            'sdlc_phases': raw.get('sdlc_workflow', []),
            'sdlc_phases_preview': raw.get('sdlc_workflow', [])[:5],
            'sdlc_phases_total': len(raw.get('sdlc_workflow', [])),
            'resource_utilization': raw.get('team_roster', []),
            'tasks_by_consultant': raw.get('team_roster', []),
            'team_roster': raw.get('team_roster', []),
            'all_projects_detailed': all_projects_detailed,
            'top_projects': raw.get('top_projects', []),
            'delivery_reporting': delivery,
            'daily_tasks': raw.get('daily_tasks', []),
            'daily_logs_enabled': raw.get('daily_logs_enabled', True),
            'daily_log_domain': raw.get('daily_log_domain', []),
            'upcoming_deadlines': raw.get('upcoming_deadlines', []),
            'overdue_task_data': raw.get('overdue_task_data', []),
            'recent_activities': raw.get('recent_activities', []),
            'alerts': raw.get('alerts', []),
            'main_tasks_total': raw.get('main_tasks_total', 0),
            'sdlc_workflow_total': raw.get('sdlc_workflow_total', 0),
            'daily_tasks_total': raw.get('daily_tasks_total', 0),
            'recent_activities_total': raw.get('recent_activities_total', 0),
            'timesheet_by_person': raw.get('timesheet_by_person', []),
            'timesheet_domain': raw.get('timesheet_domain', []),
            'overdue_task_ids': raw.get('overdue_task_ids', []),
        }

    # ══════════════════════════════════════════════════════════════════════

    # CLIENT PROJECT DETAIL (100% UNTOUCHED ORIGINAL LOGIC)

    # ══════════════════════════════════════════════════════════════════════

    def _get_client_project_detail(self, project):

        Task = request.env['project.task'].sudo()

        Milestone = request.env['project.milestone'].sudo()

        now = datetime.now()

        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        parent_tasks = Task.search([('project_id', '=', project.id)])

        subtasks = Task.search([('parent_id', 'in', parent_tasks.ids)]) if parent_tasks else Task.browse()

        all_tasks = parent_tasks | subtasks

        total_tasks = len(all_tasks)

        done_tasks = len(all_tasks.filtered(is_task_done))

        main_tasks_data = []

        for task in parent_tasks:

            children = subtasks.filtered(lambda child: child.parent_id.id == task.id)

            main_tasks_data.append({

                'id': task.id,

                'name': task.name,

                'subtask_count': len(children),

                'done_subtasks': len(children.filtered(is_task_done)),

                'subtasks': [{'id': child.id, 'name': child.name, 'stage': child.stage_id.name if child.stage_id else 'New'} for child in children],

                'stage': task.stage_id.name if task.stage_id else 'New',

            })

        milestones = Milestone.search(

            [('project_id', '=', project.id)],

            order='sequence asc, deadline asc, name asc'

        )

        milestones_data = []

        overall_progress_sum = 0

        milestone_weight = 100 / len(milestones) if len(milestones) > 0 else 0

        for ms in milestones:

            ms_direct_tasks = all_tasks.filtered(lambda t: t.milestone_id.id == ms.id)

            ms_subtasks = subtasks.filtered(lambda t: t.parent_id.id in ms_direct_tasks.ids)

            ms_tasks = ms_direct_tasks | ms_subtasks

            ms_total = len(ms_tasks)

            ms_done = len(ms_tasks.filtered(is_task_done))

            ms_progress = round((ms_done / ms_total) * 100) if ms_total else 0

            is_reached = bool(ms.is_reached)

            if is_reached:

                acceptance_status = 'signed'

                acceptance_label = 'Signed'

            elif ms_progress == 100 and ms_total > 0:

                acceptance_status = 'awaiting'

                acceptance_label = 'Awaiting'

            elif ms_progress > 0:

                acceptance_status = 'in_progress'

                acceptance_label = 'In Progress'

            else:

                acceptance_status = 'upcoming'

                acceptance_label = 'Pending'

            overall_progress_sum += milestone_weight * (ms_progress / 100.0)

            milestones_data.append({

                'id': ms.id,

                'name': ms.name,

                'sequence': ms.sequence,

                'deadline': ms.deadline.strftime('%b %d, %Y') if ms.deadline else '',

                'is_reached': is_reached,

                'acceptance_status': acceptance_status,

                'acceptance_label': acceptance_label,

                'total_tasks': ms_total,

                'done_tasks': ms_done,

                'progress': ms_progress,

            })

        if len(milestones) > 0:

            overall_progress = round(overall_progress_sum)

        else:

            overall_progress = round((done_tasks / total_tasks) * 100) if total_tasks else 0

        ms_task_dates = {}

        for ms in milestones:

            ms_direct = all_tasks.filtered(lambda t: t.milestone_id.id == ms.id)

            ms_sub = subtasks.filtered(lambda t: t.parent_id.id in ms_direct.ids)

            ms_all = ms_direct | ms_sub

            deadlines = [t.date_deadline for t in ms_all if t.date_deadline]

            ms_task_dates[ms.id] = (

                min(deadlines) if deadlines else None,

                max(deadlines) if deadlines else None,

            )

        timeline = []

        prev_end_date = None

        for i, ms in enumerate(milestones):

            ms_data = milestones_data[i]

            task_min, task_max = ms_task_dates.get(ms.id, (None, None))

            if ms.deadline:

                end_date = ms.deadline

            elif task_max:

                end_date = task_max

            else:

                end_date = None

            if prev_end_date:

                start_date = prev_end_date

            elif project.create_date:

                start_date = project.create_date.date()

            elif task_min:

                start_date = task_min

            else:

                start_date = None

            start_str = start_date.strftime('%b %d') if start_date else ''

            end_str   = end_date.strftime('%b %d')   if end_date   else ''

            bar_width = ms_data['progress'] or 5

            timeline.append({

                'name':       ms_data['name'],

                'start':      start_str,

                'end':        end_str,

                'progress':   bar_width,

                'is_reached': ms_data['is_reached'],

                'has_dates':  bool(start_str or end_str),

            })

            prev_end_date = end_date

        ClientAction = request.env['project.client.action'].sudo()

        client_actions_records = ClientAction.search([('project_id', '=', project.id)], order='is_done asc, date_due asc, create_date desc')

        client_actions = []

        for ca in client_actions_records:

            client_actions.append({

                'id': ca.id,

                'name': ca.name,

                'date_due': ca.date_due.strftime('%b %d') if ca.date_due else '',

                'is_done': ca.is_done,

                'status': ca.status,

                'contact': ca.assigned_partner_id.name if ca.assigned_partner_id else '',

            })

        RiskIssue = request.env['project.risk.issue'].sudo()
        try:
            request.env.cr.execute("""
                ALTER TABLE project_risk_issue 
                ADD COLUMN IF NOT EXISTS submitted_date date,
                ADD COLUMN IF NOT EXISTS closed_date date;
                UPDATE project_risk_issue 
                SET submitted_date = COALESCE(submitted_date, create_date::date, CURRENT_DATE) 
                WHERE submitted_date IS NULL;
            """)
        except Exception:
            pass

        risk_issue_records = RiskIssue.search([('project_id', '=', project.id)], order='severity desc, create_date desc')

        risks_and_issues = []

        for ri in risk_issue_records:

            risks_and_issues.append({

                'id': ri.id,

                'name': ri.name,

                'type': ri.type,

                'severity': ri.severity,

                'status': ri.status,

                'assigned_to': ri.assigned_user_id.name if ri.assigned_user_id else '',

                'target_date': ri.target_date.strftime('%b %d') if ri.target_date else '',

                'submitted_date': ri.submitted_date.strftime('%b %d, %Y') if ri.submitted_date else '',

                'closed_date': ri.closed_date.strftime('%b %d, %Y') if ri.closed_date else '',

            })

        project_info = {
            'id': project.id,
            'name': project.name,
            'status': project.x_project_status,
            'start_date': project.create_date.strftime('%b %d, %Y') if project.create_date else '',
            'overall_progress': overall_progress,
            'total_tasks': total_tasks,
            'done_tasks': done_tasks,
            'done_task_ids': all_tasks.filtered(is_task_done).ids,
            'remaining_task_ids': all_tasks.filtered(lambda t: not is_task_done(t)).ids,
            'all_task_ids': all_tasks.ids,
        }

        stage_data = {}

        for task in all_tasks:

            if is_task_done(task):

                stage_name = 'Done'

            else:

                stage_name = task.stage_id.name if task.stage_id else 'Unknown'

            stage_data[stage_name] = stage_data.get(stage_name, 0) + 1

        stage_order = ['New', 'In Progress', 'Done', 'Cancelled']

        for s in stage_data:

            if s not in stage_order:

                stage_order.append(s)

        tasks_by_status = [{'label': s, 'count': stage_data.get(s, 0)} for s in stage_order if stage_data.get(s, 0) > 0]

        user_task_counts = {}

        for task in all_tasks:

            for user in task.user_ids:

                if user.name not in user_task_counts:

                    user_task_counts[user.name] = 0

                user_task_counts[user.name] += 1

        tasks_by_consultant = [

            {'name': name, 'count': count}

            for name, count in sorted(user_task_counts.items(), key=lambda x: x[1], reverse=True)

        ][:8]

        workload = []

        for ms in milestones:

            ms_direct_tasks = all_tasks.filtered(lambda t: t.milestone_id.id == ms.id)

            ms_subtasks = subtasks.filtered(lambda t: t.parent_id.id in ms_direct_tasks.ids)

            ms_tasks = ms_direct_tasks | ms_subtasks

            if len(ms_tasks) > 0:

                workload.append({

                    'label': ms.name,

                    'count': len(ms_tasks),

                })

        unassigned_parents = parent_tasks.filtered(lambda t: not t.milestone_id)

        unassigned_subtasks = subtasks.filtered(lambda t: t.parent_id.id in unassigned_parents.ids)

        unassigned_tasks = unassigned_parents | unassigned_subtasks

        if len(unassigned_tasks) > 0:

            workload.append({

                'label': 'Unassigned',

                'count': len(unassigned_tasks),

            })

        go_live_readiness = overall_progress

        next_30_days = today.date() + timedelta(days=30)

        upcoming = parent_tasks.filtered(

            lambda t: to_date(t.date_deadline) and today.date() <= to_date(t.date_deadline) <= next_30_days and not is_task_done(t)

        )

        upcoming_subtasks = subtasks.filtered(

            lambda t: to_date(t.date_deadline) and today.date() <= to_date(t.date_deadline) <= next_30_days and not is_task_done(t)

        )

        upcoming = (upcoming | upcoming_subtasks).sorted('date_deadline')[:8]

        upcoming_deadlines = []

        for task in upcoming:

            task_dl = to_date(task.date_deadline)

            days_left = (task_dl - today.date()).days if task_dl else 0

            upcoming_deadlines.append({

                'id': task.id,

                'name': task.name,

                'deadline': task.date_deadline.strftime('%b %d') if task.date_deadline else '',

                'days_left': days_left,

                'critical': days_left <= 3,

            })

        task_timesheets = []

        if 'account.analytic.line' in request.env and all_tasks:

            AnalyticLine = request.env['account.analytic.line'].sudo()

            task_ts_data = AnalyticLine.read_group(

                [('task_id', 'in', all_tasks.ids)],

                ['task_id', 'unit_amount'],

                ['task_id']

            )

            task_dict = {t.id: t for t in all_tasks}

            for ts in task_ts_data:

                task_id_val = ts['task_id'][0] if ts['task_id'] else False

                task_name = ts['task_id'][1] if ts['task_id'] else 'Unknown'

                if task_id_val:

                    task = task_dict.get(task_id_val)

                    allocated_hours = getattr(task, 'allocated_hours', 0.0) if task else 0.0

                    total_hours = round(ts['unit_amount'], 2) if ts.get('unit_amount') else 0.0

                    is_delayed = False

                    task_dl = to_date(task.date_deadline) if task else None

                    if task and not is_task_done(task) and task_dl and task_dl < today.date():

                        is_delayed = True

                    if allocated_hours > 0 and total_hours > allocated_hours:

                        status = 'Over Allocated'

                        status_color = 'danger'

                    elif is_delayed:

                        status = 'Delayed'

                        status_color = 'warning'

                    else:

                        status = 'On Track'

                        status_color = 'success'

                    task_timesheets.append({

                        'task_id': task_id_val,

                        'task_name': task_name,

                        'allocated_hours': round(allocated_hours, 2),

                        'total_hours': total_hours,

                        'status': status,

                        'status_color': status_color,

                    })

            task_timesheets = sorted(task_timesheets, key=lambda x: x['total_hours'], reverse=True)[:10]

        return {

            'project': project_info,

            'milestones': milestones_data,

            'main_tasks': main_tasks_data,

            'client_actions': client_actions,

            'risks_and_issues': risks_and_issues,

            'tasks_by_status': tasks_by_status,

            'tasks_by_consultant': tasks_by_consultant,

            'workload': workload,

            'go_live_readiness': go_live_readiness,

            'upcoming_deadlines': upcoming_deadlines,

            'timeline': timeline,

            'task_timesheets': task_timesheets,

        }

    # ══════════════════════════════════════════════════════════════════════

    # INTERNAL PROJECT DETAIL (INDIVIDUAL INTERNAL PROJECT LAYOUT)

    # ══════════════════════════════════════════════════════════════════════

    def _get_internal_project_detail(self, project, date_filter='all'):

        Task = request.env['project.task'].sudo()

        Milestone = request.env['project.milestone'].sudo()

        now = datetime.now()

        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        today_date = today.date()

        parent_tasks = Task.search([('project_id', '=', project.id), ('parent_id', '=', False)])

        trend_parent_tasks = parent_tasks

        trend_subtasks = get_task_descendants(Task, trend_parent_tasks)

        trend_tasks = trend_parent_tasks | trend_subtasks

        if date_filter in ('day', 'month', 'year'):

            start_date = today_date if date_filter == 'day' else (today_date.replace(day=1) if date_filter == 'month' else today_date.replace(month=1, day=1))

            filtered_parent = parent_tasks.filtered(

                lambda t: (to_date(t.create_date) and to_date(t.create_date) >= start_date)

                or (to_date(t.date_deadline) and to_date(t.date_deadline) >= start_date)

                or (to_date(t.write_date) and to_date(t.write_date) >= start_date)

                or not is_task_done(t)

            )

            if filtered_parent:

                parent_tasks = filtered_parent

        subtasks = get_task_descendants(Task, parent_tasks)

        all_tasks = parent_tasks | subtasks

        total_tasks = len(all_tasks)

        done_tasks = len(all_tasks.filtered(is_task_done))

        overdue_tasks_list = all_tasks.filtered(lambda t: t.x_is_overdue)

        overdue_tasks = len(overdue_tasks_list)

        subtask_only = subtasks  # already computed

        total_subtasks = len(subtasks)

        planning_tasks = len(parent_tasks.filtered(lambda t: t.stage_id and canonical_internal_stage_label(t.stage_id.name) == 'Planning' and not is_task_done(t)))

        rework_tasks = len(parent_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t)))

        active_tasks = len(parent_tasks.filtered(lambda t: not is_task_done(t) and not (t.stage_id and (canonical_internal_stage_label(t.stage_id.name) == 'Planning' or 'rework' in t.stage_id.name.lower()))))

        total_timesheet_hours = 0.0

        timesheet_by_person = []

        if 'account.analytic.line' in request.env:

            AnalyticLine = request.env['account.analytic.line'].sudo()

            timesheet_domain = [('project_id', '=', project.id)]

            ts_agg = AnalyticLine.read_group(

                timesheet_domain,

                ['unit_amount'],

                []

            )

            if ts_agg:

                total_timesheet_hours = round(ts_agg[0].get('unit_amount', 0.0), 1)

            person_groups = AnalyticLine.read_group(

                timesheet_domain,

                ['unit_amount', 'employee_id'],

                ['employee_id'],

            )

            for group in person_groups:

                employee = group.get('employee_id')

                timesheet_by_person.append({

                    'employee_id': employee[0] if employee else False,

                    'name': employee[1] if employee else 'Unassigned',

                    'hours': round(group.get('unit_amount') or 0.0, 1),

                })

            timesheet_by_person.sort(key=lambda row: row['hours'], reverse=True)

        main_tasks_data = []

        for task in parent_tasks:

            children = subtasks.filtered(lambda child: child.parent_id.id == task.id)

            children_data = []

            for c in children:

                children_data.append({

                    'id': c.id,

                    'name': c.name,

                    'stage': c.stage_id.name if c.stage_id else 'New',

                    'is_done': is_task_done(c),

                    'deadline': c.date_deadline.strftime('%b %d, %Y') if c.date_deadline else '',

                })

            children_data = children_data[:5]

            sub_count = len(children)

            sub_done = len(children.filtered(is_task_done))

            pct = round((sub_done / sub_count) * 100) if sub_count > 0 else (100 if is_task_done(task) else 0)

            if is_task_done(task) or (sub_count > 0 and sub_done == sub_count):

                status_label = 'Completed'

                status_color = 'success'

            elif pct > 0 or (task.stage_id and task.stage_id.name in ('In Progress', 'In Development', 'Testing & Review')):

                status_label = 'In Progress'

                status_color = 'primary'

            elif task.stage_id and canonical_internal_stage_label(task.stage_id.name) == 'Planning':

                status_label = 'Planning'

                status_color = 'warning'

            elif task.stage_id and 'rework' in task.stage_id.name.lower():

                status_label = 'Re-Work'

                status_color = 'danger'

            else:

                status_label = 'Not Started'

                status_color = 'secondary'

            main_tasks_data.append({

                'id': task.id,

                'name': task.name,

                'project': project.name,

                'subtasks_count': sub_count,

                'done_subtasks': sub_done,

                'subtask_str': f"{sub_done}/{sub_count}" if sub_count > 0 else ("1/1" if is_task_done(task) else "0/1"),

                'progress': pct,

                'status': status_label,

                'status_color': status_color,

                'due_date': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else (task.create_date.strftime('%b %d, %Y') if task.create_date else 'No Date'),

                'subtasks': children_data,

                'stage': task.stage_id.name if task.stage_id else 'New',

            })

        milestones = Milestone.search([('project_id', '=', project.id)], order='sequence asc, deadline asc, name asc')

        milestones_data = []

        for ms in milestones:

            ms_d = all_tasks.filtered(lambda t: t.milestone_id.id == ms.id)

            ms_s = subtasks.filtered(lambda t: t.parent_id.id in ms_d.ids)

            ms_all = ms_d | ms_s

            ms_tot = len(ms_all)

            ms_dn = len(ms_all.filtered(is_task_done))

            ms_pct = round((ms_dn / ms_tot) * 100) if ms_tot else 0

            milestones_data.append({

                'id': ms.id,

                'name': ms.name,

                'deadline': ms.deadline.strftime('%b %d, %Y') if ms.deadline else '',

                'is_reached': bool(ms.is_reached),

                'total_tasks': ms_tot,

                'done_tasks': ms_dn,

                'progress': ms_pct,

            })

        overall_progress = round((done_tasks / total_tasks) * 100) if total_tasks else 0

        project_info = {
            'id': project.id,
            'name': project.name,
            'status': project.x_project_status,
            'start_date': project.create_date.strftime('%b %d, %Y') if project.create_date else '',
            'overall_progress': overall_progress,
            'total_tasks': total_tasks,
            'done_tasks': done_tasks,
            'done_task_ids': all_tasks.filtered(is_task_done).ids,
            'remaining_task_ids': all_tasks.filtered(lambda t: not is_task_done(t)).ids,
            'all_task_ids': all_tasks.ids,
        }

        Stage = request.env['project.task.type'].sudo()

        # Use this project's configured workflow stages, then include only
        # stages actually used by this project's tasks. Avoid unrelated
        # global stages from other projects (TODO, Week 1, Inbox, etc.).
        phase_stages = project.type_ids.filtered(lambda stage: stage.active and not stage.user_id)
        phase_stages |= all_tasks.mapped('stage_id')

        phase_stages = phase_stages.sorted(lambda stage: (stage.sequence, stage.id))

        tasks_by_stage = []

        sdlc_phases = []

        phase_by_label = {}

        project_phase_labels = INTERNAL_PHASE_LABELS if project.x_project_type == 'internal' else SDLC_PHASE_LABELS

        for stage in phase_stages:

            phase_label = canonical_dashboard_stage_label(stage.name, project.x_project_type)

            # Several projects may expose shared and project-specific stages

            # with the same spelling/case. One canonical phase is enough.

            if phase_label in project_phase_labels:
                phase_by_label.setdefault(phase_label, stage)

        phase_order = list(project_phase_labels)
        for phase_label in project_phase_labels:
            phase_by_label.setdefault(phase_label, False)

        sdlc_task_count = sum(
            1 for task in parent_tasks
            if task.stage_id and canonical_dashboard_stage_label(task.stage_id.name, project.x_project_type) in project_phase_labels
        ) or 1

        pipeline_order = (
            ['New', 'In Progress', 'Done'] if project.x_project_type == 'internal'
            else ['Planning', 'Requirement Analysis', 'In Development', 'Testing & Review', 'Implemented']
        )
        pipeline_rank = {p: i for i, p in enumerate(pipeline_order, 1)}
        total_parent_tasks = len(parent_tasks)

        for phase_label in phase_order:

            stage = phase_by_label.get(phase_label)

            stage_tasks = parent_tasks.filtered(

                lambda task: (canonical_dashboard_stage_label(task.stage_id.name, project.x_project_type) if task.stage_id else 'Unassigned') == phase_label

            )

            stage_deadlines = sorted(task.date_deadline for task in stage_tasks if task.date_deadline)

            stage_name_lower = phase_label.lower()

            if phase_label in pipeline_rank:
                target_rank = pipeline_rank[phase_label]
                if total_parent_tasks == 0:
                    stage_progress = 0
                    stage_status = 'Not Started'
                else:
                    task_progs = []
                    for task in parent_tasks:
                        t_stage = canonical_dashboard_stage_label(task.stage_id.name, project.x_project_type) if task.stage_id else ('New' if project.x_project_type == 'internal' else 'Planning')
                        t_rank = pipeline_rank.get(t_stage, 0)
                        terminal_phase = 'Done' if project.x_project_type == 'internal' else 'Implemented'
                        if t_rank > target_rank or (t_rank == target_rank and phase_label == terminal_phase):
                            task_progs.append(100)
                        elif t_rank == target_rank:
                            task_subtasks = subtasks.filtered(lambda st: st.parent_id.id == task.id)
                            if task_subtasks:
                                done_cnt = len(task_subtasks.filtered(is_task_done))
                                task_progs.append(round(done_cnt * 100.0 / len(task_subtasks)))
                            else:
                                task_progs.append(0)
                        else:
                            task_progs.append(0)
                    stage_progress = round(sum(task_progs) / len(task_progs)) if task_progs else 0
                    if stage_progress == 100:
                        stage_status = 'Completed'
                    elif stage_tasks or stage_progress > 0:
                        stage_status = 'In Progress'
                    else:
                        stage_status = 'Not Started'
            else:
                if not stage_tasks:
                    stage_progress = 0
                    stage_status = 'Not Started'
                elif phase_label == 'Cancelled':
                    stage_progress = 100
                    stage_status = 'Cancelled'
                elif phase_label == 'On Hold':
                    stage_progress = 0
                    stage_status = 'On Hold'
                elif phase_label == 'Rework':
                    rw_subtasks = subtasks.filtered(lambda st: st.parent_id.id in stage_tasks.ids)
                    if rw_subtasks:
                        stage_progress = round(len(rw_subtasks.filtered(is_task_done)) * 100.0 / len(rw_subtasks))
                    else:
                        stage_progress = 0
                    stage_status = 'In Progress'
                else:
                    stage_progress = 0
                    stage_status = 'In Progress'

            tasks_by_stage.append({

                'label': phase_label,

                'stage_id': stage.id if stage else False,

                'count': len(stage_tasks),

                'pct': round(len(stage_tasks) * 100.0 / sdlc_task_count, 1),

                'task_ids': stage_tasks.ids,

            })

            sdlc_phases.append({

                'phase': phase_label,

                'stage_id': stage.id if stage else False,

                'task_ids': stage_tasks.ids,

                'task_count': len(stage_tasks),

                'progress': stage_progress,

                'status': stage_status,

                'due_date': stage_deadlines[0].strftime('%b %d, %Y') if stage_deadlines else 'No deadline',

                'is_rework': 'rework' in stage_name_lower,

                'is_planning': phase_label == 'Planning',

            })

        sdlc_phases_total = len(sdlc_phases)

        sdlc_phases_preview = sdlc_phases[:5]

        user_tasks_map = {}
        for task in all_tasks:
            for user in task.user_ids:
                if user.id not in user_tasks_map:
                    user_tasks_map[user.id] = {'user': user, 'tasks': task}
                else:
                    user_tasks_map[user.id]['tasks'] |= task
        if project.user_id and project.user_id.id not in user_tasks_map:
            user_tasks_map[project.user_id.id] = {'user': project.user_id, 'tasks': all_tasks.filtered(lambda t: False)}

        resource_utilization = []
        for uid, udata in user_tasks_map.items():
            user = udata['user']
            u_tasks = udata['tasks']
            u_active = u_tasks.filtered(lambda t: not is_task_done(t))
            u_done = u_tasks.filtered(is_task_done)
            u_overdue = u_tasks.filtered(lambda t: t.x_is_overdue and not is_task_done(t))
            u_rework = u_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t))
            u_testing = u_tasks.filtered(lambda t: t.stage_id and ('test' in t.stage_id.name.lower() or 'review' in t.stage_id.name.lower()) and not is_task_done(t))
            u_dev = u_tasks.filtered(lambda t: t.stage_id and ('dev' in t.stage_id.name.lower() or t.stage_id.name == 'In Progress') and not is_task_done(t))
            u_planning = u_tasks.filtered(lambda t: t.stage_id and ('plan' in t.stage_id.name.lower() or 'new' in t.stage_id.name.lower()) and not is_task_done(t))
            u_req = u_tasks.filtered(lambda t: t.stage_id and 'requirement' in t.stage_id.name.lower() and not is_task_done(t))
            u_hold = u_tasks.filtered(lambda t: t.stage_id and 'hold' in t.stage_id.name.lower() and not is_task_done(t))
            u_cancelled = u_tasks.filtered(lambda t: t.state == '1_canceled' or (t.stage_id and 'cancel' in t.stage_id.name.lower()))

            u_ontime = 0
            u_delayed = 0
            for dt in u_done:
                if dt.completed_date and dt.end_date:
                    if dt.completed_date <= dt.end_date:
                        u_ontime += 1
                    else:
                        u_delayed += 1
                elif dt.date_end and dt.date_deadline:
                    if dt.date_end <= dt.date_deadline:
                        u_ontime += 1
                    else:
                        u_delayed += 1
                else:
                    u_ontime += 1

            planned_h = sum(u_tasks.mapped('allocated_hours'))
            logged_h = sum(u_tasks.mapped('effective_hours'))
            util_pct = round((logged_h / planned_h) * 100) if planned_h > 0 else (round((len(u_done) / len(u_tasks)) * 100) if u_tasks else 0)

            if len(u_rework) > 0 or len(u_hold) > 0:
                u_status = 'Attention / Blocked'
                u_status_color = 'danger'
            elif len(u_testing) > 0:
                u_status = 'In Review'
                u_status_color = 'warning'
            elif len(u_active) > 0:
                u_status = 'In Development'
                u_status_color = 'success'
            else:
                u_status = 'Available / Idle'
                u_status_color = 'secondary'

            resource_utilization.append({
                'id': uid,
                'user_id': uid,
                'name': user.name,
                'avatar_url': f'/web/image?model=res.users&id={uid}&field=avatar_128',
                'job_title': getattr(user, 'function', False) or 'Technical Engineer',
                'initial': user.name[:1].upper() if user.name else 'E',
                'avatar_color': ('#3b82f6' if uid % 5 == 0 else '#10b981' if uid % 5 == 1 else '#f59e0b' if uid % 5 == 2 else '#8b5cf6' if uid % 5 == 3 else '#ec4899'),
                'utilization': util_pct,
                'utilization_rate': util_pct,
                'planned_hours': round(planned_h, 1),
                'logged_hours': round(logged_h, 1),
                'allocated_hours': round(planned_h, 1),
                'effective_hours': round(logged_h, 1),
                'remaining_hours': max(0.0, round(planned_h - logged_h, 1)),
                'done_tasks': len(u_done),
                'total_tasks': len(u_tasks),
                'active_tasks': len(u_active),
                'overdue_tasks': len(u_overdue),
                'rework_tasks': len(u_rework),
                'testing_tasks': len(u_testing),
                'in_dev_tasks': len(u_dev),
                'planning_tasks': len(u_planning),
                'req_analysis_tasks': len(u_req),
                'on_hold_tasks': len(u_hold),
                'cancelled_tasks': len(u_cancelled),
                'planning_tasks_count': len(u_planning),
                'req_analysis_tasks_count': len(u_req),
                'in_dev_tasks_count': len(u_dev),
                'testing_tasks_count': len(u_testing),
                'implemented_tasks_count': len(u_done),
                'rework_tasks_count': len(u_rework),
                'on_hold_tasks_count': len(u_hold),
                'cancelled_tasks_count': len(u_cancelled),
                'active_tasks_count': len(u_active),
                'completed_tasks_count': len(u_done),
                'overdue_tasks_count': len(u_overdue),
                'total_tasks_count': len(u_tasks),
                'completed_on_time': u_ontime,
                'completed_delayed': u_delayed,
                'status': u_status,
                'status_label': u_status,
                'status_color': u_status_color,
                'task_ids': u_tasks.ids,
                'active_task_ids': u_active.ids,
                'done_task_ids': u_done.ids,
                'overdue_task_ids': u_overdue.ids,
                'rework_task_ids': u_rework.ids,
                'dev_task_ids': u_dev.ids,
                'in_dev_task_ids': u_dev.ids,
                'testing_task_ids': u_testing.ids,
                'planning_task_ids': u_planning.ids,
                'req_analysis_task_ids': u_req.ids,
                'on_hold_task_ids': u_hold.ids,
                'cancelled_task_ids': u_cancelled.ids,
            })
        resource_utilization = sorted(resource_utilization, key=lambda x: (x['active_tasks'], x['total_tasks']), reverse=True)

        # Build the project detail workflow from canonical stages so legacy aliases
        # resolve once and tasks cannot appear in multiple SDLC phases.
        sdlc_workflow = []
        workflow_labels = INTERNAL_PHASE_LABELS if project.x_project_type == 'internal' else SDLC_PHASE_LABELS
        for phase_label in workflow_labels:
            phase_tasks = all_tasks.filtered(
                lambda task: task.stage_id and canonical_dashboard_stage_label(task.stage_id.name, project.x_project_type) == phase_label
            )
            if not phase_tasks:
                continue
            phase_done = len(phase_tasks.filtered(is_task_done))
            phase_pct = round(phase_done * 100 / len(phase_tasks))
            due_dates = [to_date(task.date_deadline) for task in phase_tasks if task.date_deadline]
            phase_due = min(due_dates) if due_dates else None
            sdlc_workflow.append({
                'phase': phase_label,
                'task_count': len(phase_tasks),
                'progress': phase_pct,
                'status': 'Completed' if phase_pct == 100 else ('In Progress' if phase_pct else 'Not Started'),
                'status_color': 'success' if phase_pct == 100 else 'primary',
                'due_date': phase_due.strftime('%b %d, %Y') if phase_due else 'No deadline',
                'is_rework': phase_label == 'Rework',
                'is_planning': phase_label in ('Planning', 'New'),
                'stage_id': phase_tasks[0].stage_id.id,
                'task_ids': phase_tasks.ids,
            })
        daily_log_data = get_daily_log_data(all_tasks, date_filter, today_date)

        daily_tasks = daily_log_data['items']

        daily_tasks_total = daily_log_data['total']

        upcoming = (parent_tasks | subtasks).filtered(

            lambda t: to_date(t.date_deadline) and to_date(t.date_deadline) >= today_date and not is_task_done(t)

        ).sorted('date_deadline')[:5]

        if not upcoming:

            upcoming = (parent_tasks | subtasks).filtered(lambda t: t.date_deadline and not is_task_done(t)).sorted('date_deadline')[:5]

        upcoming_deadlines = []

        for task in upcoming:

            task_dl = to_date(task.date_deadline)

            days_left = (task_dl - today_date).days if task_dl else 0

            upcoming_deadlines.append({

                'id': task.id,

                'name': task.name,

                'deadline': task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else 'Upcoming',

                'days_left': days_left,

            })

        overdue_task_data = []

        for task in overdue_tasks_list[:5]:

            task_dl = to_date(task.date_deadline)

            days_od = (today_date - task_dl).days if task_dl else 1

            overdue_task_data.append({

                'id': task.id,

                'name': task.name,

                'days_overdue': days_od,

                'time_ago': f"{days_od} days ago",

                'stage': task.stage_id.name if task.stage_id else '',

            })

        overdue_task_data = sorted(overdue_task_data, key=lambda x: x['days_overdue'], reverse=True)

        recent_tasks = (parent_tasks | subtasks).sorted('create_date', reverse=True)[:5]

        recent_activities = []

        for task in recent_tasks:

            delta = now - task.create_date if task.create_date else timedelta(hours=2)

            if delta.days == 0:

                hrs = delta.seconds // 3600

                time_ago = f"{max(1, hrs)} hours ago" if hrs > 0 else f"{max(1, delta.seconds // 60)} mins ago"

            elif delta.days == 1:

                time_ago = "1 day ago"

            else:

                time_ago = f"{delta.days} days ago"

            recent_activities.append({

                'id': task.id,

                'name': task.name,

                'time_ago': time_ago,

                'stage': task.stage_id.name if task.stage_id else '',

            })

        alerts = []

        if overdue_tasks > 0:

            alerts.append({'level': 'danger', 'message': f"{overdue_tasks} tasks are overdue in this project"})

        proj_rw = len(all_tasks.filtered(lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t)))

        if proj_rw > 0:

            alerts.append({'level': 'warning', 'message': f"{proj_rw} task(s) require re-work"})

        main_tasks_total = len(main_tasks_data)

        main_tasks_data = main_tasks_data[:5]

        sdlc_workflow_total = len(sdlc_workflow) if sdlc_workflow else 0

        sdlc_workflow = sdlc_workflow[:5] if sdlc_workflow else []

        recent_activities_total = len(recent_activities)

        recent_activities = recent_activities[:5]

        kpis = {
            'total_tasks': total_tasks,
            'total_subtasks': total_subtasks,
            'active_tasks': active_tasks,
            'planning_tasks': planning_tasks,
            'rework_tasks': rework_tasks,
            'completed_tasks': done_tasks,
            'overdue_tasks': overdue_tasks,
            'total_timesheet_hours': total_timesheet_hours,
            'timesheet_people_count': len(timesheet_by_person),
        }
        windows = comparison_windows(date_filter, today_date)
        add_metric_trend(kpis, 'total_tasks', trend_tasks, lambda t: True, lambda t: t.create_date, windows, label='Tasks created')
        add_metric_trend(kpis, 'total_subtasks', trend_subtasks, lambda t: True, lambda t: t.create_date, windows, label='Subtasks created')
        add_metric_trend(kpis, 'active_tasks', trend_parent_tasks, lambda t: not is_task_done(t) and not (t.stage_id and (canonical_internal_stage_label(t.stage_id.name) == 'Planning' or 'rework' in t.stage_id.name.lower())), lambda t: t.date_last_stage_update, windows, label='Current active tasks updated')
        add_metric_trend(kpis, 'planning_tasks', trend_parent_tasks, lambda t: t.stage_id and canonical_internal_stage_label(t.stage_id.name) == 'Planning' and not is_task_done(t), lambda t: t.date_last_stage_update, windows, neutral_tone=True, label='Current Planning tasks updated')
        add_metric_trend(kpis, 'rework_tasks', trend_parent_tasks, lambda t: t.stage_id and 'rework' in t.stage_id.name.lower() and not is_task_done(t), lambda t: t.date_last_stage_update, windows, neutral_tone=True, label='Current Rework tasks updated')
        add_metric_trend(kpis, 'completed_tasks', trend_tasks, is_task_done, lambda t: t.date_end or t.date_last_stage_update, windows, label='Tasks completed')
        add_metric_trend(kpis, 'overdue_tasks', trend_tasks, lambda t: t.x_is_overdue and not is_task_done(t), lambda t: t.date_deadline, windows, inverse=True, label='Tasks newly overdue')

        return {

            'project': project_info,

            'kpis': kpis,

            'milestones': milestones_data,

            'main_tasks': main_tasks_data,

            'main_and_subtasks': main_tasks_data,

            'subtask_ids': subtasks.ids,

            'client_actions': [],

            'risks_and_issues': [],

            'tasks_by_status': tasks_by_stage,

            'tasks_by_stage': tasks_by_stage,
            'sdlc_phases_total_tasks': sum(s['count'] for s in tasks_by_stage if s['label'] in SDLC_PHASE_LABELS),

            'sdlc_phases': sdlc_phases,

            'sdlc_phases_preview': sdlc_phases_preview,

            'sdlc_phases_total': sdlc_phases_total,

            'tasks_by_consultant': resource_utilization,

            'resource_utilization': resource_utilization,

            'team_roster': resource_utilization,

            'resource_task_ids': all_tasks.filtered(lambda task: bool(task.user_ids)).ids,

            'sdlc_workflow': sdlc_workflow,

            'daily_tasks': daily_tasks,

            'daily_logs_enabled': daily_log_data['enabled'],

            'daily_log_domain': daily_log_data['domain'],

            'workload': [],

            'go_live_readiness': overall_progress,

            'upcoming_deadlines': upcoming_deadlines,

            'overdue_task_data': overdue_task_data,

            'recent_activities': recent_activities,

            'alerts': alerts,

            'timeline': [],

            'task_timesheets': [],

            'timesheet_by_person': timesheet_by_person,

            'timesheet_domain': [['project_id', '=', project.id]],

            'main_tasks_total': main_tasks_total,

            'sdlc_workflow_total': sdlc_workflow_total,

            'daily_tasks_total': daily_tasks_total,

            'recent_activities_total': recent_activities_total,

        }

    @http.route('/project_dashboard_v19c/toggle_milestone_reached', type='jsonrpc', auth='user')

    def toggle_milestone_reached(self, milestone_id):

        """Toggle is_reached on a project.milestone."""

        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Access denied. Only Project team members can modify milestones.")

        milestone = request.env['project.milestone'].browse(milestone_id)

        if milestone.exists():

            milestone.write({'is_reached': not milestone.is_reached})

            return {'success': True, 'is_reached': milestone.is_reached}

        return {'error': 'Milestone not found'}

    @http.route('/project_dashboard_v19c/toggle_client_action', type='jsonrpc', auth='user')

    def toggle_client_action(self, action_id):

        """Toggle is_done on a project.client.action."""

        if not (request.env.user.has_group('project.group_project_manager') or request.env.user.has_group('project.group_project_user') or request.env.is_admin()):
            raise AccessError("Access denied. Only Project team members can modify client actions.")

        ca = request.env['project.client.action'].browse(action_id)

        if ca.exists():

            new_val = not ca.is_done

            ca.write({

                'is_done': new_val,

                'status': 'approved' if new_val else 'pending'

            })

            return {'success': True, 'is_done': new_val}

        return {'error': 'Action not found'}
