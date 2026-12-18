# -*- coding: utf-8 -*-
from datetime import date, datetime, timedelta
from odoo import http
from odoo.http import request
from odoo.exceptions import AccessError

SDLC_PHASES = [
    ('planning', 'Planning', '#6366f1'),
    ('requirement_analysis', 'Requirement Analysis', '#8b5cf6'),
    ('in_development', 'In Development', '#3b82f6'),
    ('testing_review', 'Testing & Review', '#06b6d4'),
    ('rework', 'Rework', '#f59e0b'),
    ('implemented', 'Implemented', '#10b981'),
    ('on_hold', 'On Hold', '#f97316'),
    ('cancelled', 'Cancelled', '#94a3b8'),
]

STAGE_BUCKETS = [
    ('New', '#6366f1'),
    ('In Progress', '#3b82f6'),
    ('Done', '#10b981'),
    ('Cancelled', '#94a3b8'),
]


def _to_date(val):
    if not val:
        return None
    if isinstance(val, datetime):
        return val.date()
    return val


def _is_task_cancelled(task):
    stage_name = (task.stage_id.name or '').strip().lower() if task.stage_id else ''
    if 'cancel' in stage_name:
        return True
    if getattr(task, 'state', False) == '1_canceled':
        return True
    if getattr(task, 'x_sdlc_phase', False) == 'cancelled':
        return True
    return False


def _is_task_done(task):
    if _is_task_cancelled(task):
        return False
    stage_name = (task.stage_id.name or '').strip().lower() if task.stage_id else ''
    if stage_name in ('done', 'implemented', 'complete', 'completed'):
        return True
    if getattr(task, 'state', False) == '1_done':
        return True
    if getattr(task, 'x_sdlc_phase', False) == 'implemented':
        return True
    return False


def _is_task_rework(task):
    if _is_task_cancelled(task) or _is_task_done(task):
        return False
    if getattr(task, 'x_sdlc_phase', False) == 'rework':
        return True
    stage_name = (task.stage_id.name or '').strip().lower() if task.stage_id else ''
    return 'rework' in stage_name or 're-work' in stage_name or 're work' in stage_name


def _is_task_overdue(task, today_date):
    if _is_task_done(task) or _is_task_cancelled(task):
        return False
    deadline = _to_date(task.date_deadline) or _to_date(getattr(task, 'end_date', None))
    return bool(deadline and deadline < today_date)


def _resolve_sdlc_phase(task):
    phase = getattr(task, 'x_sdlc_phase', False)
    valid_keys = {k for k, _, _ in SDLC_PHASES}
    if phase in valid_keys:
        return phase
    stage_name = ' '.join((task.stage_id.name or '').strip().replace('&', 'and').replace('-', ' ').lower().split())
    aliases = {
        'new': 'planning',
        'planning': 'planning',
        'requirement analysis': 'requirement_analysis',
        'requirements analysis': 'requirement_analysis',
        'in development': 'in_development',
        'development': 'in_development',
        'in progress': 'in_development',
        'testing and review': 'testing_review',
        'testing review': 'testing_review',
        'testing': 'testing_review',
        'rework': 'rework',
        're work': 'rework',
        'implemented': 'implemented',
        'done': 'implemented',
        'completed': 'implemented',
        'on hold': 'on_hold',
        'cancelled': 'cancelled',
        'canceled': 'cancelled',
    }
    return aliases.get(stage_name, 'planning')


def _resolve_stage_bucket(task):
    if _is_task_cancelled(task):
        return 'Cancelled'
    if _is_task_done(task):
        return 'Done'
    stage_name = (task.stage_id.name or '').strip().lower() if task.stage_id else ''
    if stage_name in ('new', 'planning', 'backlog', 'draft'):
        return 'New'
    return 'In Progress'


def _initials(name):
    parts = [p for p in (name or 'U').strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    return (parts[0][:2] if parts else 'U').upper()


def _date_cutoff(date_filter, today_date):
    if date_filter == 'week':
        return today_date - timedelta(days=7)
    if date_filter == 'month':
        return today_date - timedelta(days=30)
    if date_filter == 'quarter':
        return today_date - timedelta(days=90)
    if date_filter == 'year':
        return today_date - timedelta(days=365)
    return None


class PerformanceHubController(http.Controller):

    @http.route('/project_dashboard_v19c/performance_hub_data', type='jsonrpc', auth='user')
    def get_performance_hub_data(self, mode='team', user_id=None, date_filter='all', project_id=None, risk_severity='all', **kwargs):
        user = request.env.user
        if not (
            user.has_group('project.group_project_manager')
            or user.has_group('project.group_project_user')
            or user.is_admin()
        ):
            raise AccessError("You do not have access to the Technical Dashboard.")

        Project = request.env['project.project'].sudo()
        Task = request.env['project.task'].sudo()
        Timesheet = request.env['account.analytic.line'].sudo()
        ClientAction = request.env['project.client.action'].sudo()
        RiskIssue = request.env['project.risk.issue'].sudo()
        Users = request.env['res.users'].sudo()

        today_date = date.today()
        cutoff = _date_cutoff(date_filter, today_date)

        # 1. Scope strictly to Technical Projects
        base_tech_projects = Project.search([
            ('active', '=', True),
            ('x_project_type', '=', 'technical'),
        ], order='name asc')

        project_options = [{'id': p.id, 'name': p.name} for p in base_tech_projects]

        selected_project_id = int(project_id) if project_id else None
        all_projects = (
            base_tech_projects.filtered(lambda p: p.id == selected_project_id)
            if selected_project_id
            else base_tech_projects
        )

        # 2. Tasks in scope (both main tasks and subtasks)
        task_domain = [('active', '=', True), ('project_id', 'in', all_projects.ids)]
        if cutoff:
            task_domain.append(('create_date', '>=', datetime.combine(cutoff, datetime.min.time())))
        all_tasks = Task.search(task_domain)

        # 3. Team roster (project leads, assigned project users, task assignees)
        member_ids = set()
        for p in all_projects:
            if p.user_id and p.user_id.active:
                member_ids.add(p.user_id.id)
            if hasattr(p, 'x_assigned_user_ids'):
                for u in p.x_assigned_user_ids:
                    if u.active:
                        member_ids.add(u.id)
        for t in all_tasks:
            for u in t.user_ids:
                if u.active:
                    member_ids.add(u.id)
        if not member_ids:
            member_ids.add(user.id)

        team_users = Users.browse(list(member_ids)).filtered(lambda u: u.active).sorted(key=lambda u: u.name)
        team_members_meta = [
            {
                'id': u.id,
                'name': u.name,
                'initials': _initials(u.name),
                'job_title': (u.employee_id.job_title if getattr(u, 'employee_id', False) and u.employee_id.job_title else 'Engineer'),
            }
            for u in team_users
        ]

        selected_user_id = None
        if mode == 'individual':
            if user_id:
                selected_user_id = int(user_id)
            elif user.id in member_ids:
                selected_user_id = user.id
            else:
                selected_user_id = team_users[0].id if team_users else user.id

        # 4. Timesheets in scope
        ts_domain = [('project_id', 'in', all_projects.ids)]
        if cutoff:
            ts_domain.append(('date', '>=', cutoff))
        all_timesheets = Timesheet.search(ts_domain)

        hours_by_task = {}
        hours_by_project = {}
        hours_by_user = {}
        hours_by_project_user = {}
        for ts in all_timesheets:
            amt = float(ts.unit_amount or 0.0)
            if ts.task_id:
                hours_by_task[ts.task_id.id] = hours_by_task.get(ts.task_id.id, 0.0) + amt
            if ts.project_id:
                hours_by_project[ts.project_id.id] = hours_by_project.get(ts.project_id.id, 0.0) + amt
            ts_uid = ts.user_id.id if ts.user_id else (ts.employee_id.user_id.id if ts.employee_id and ts.employee_id.user_id else None)
            if ts_uid:
                hours_by_user[ts_uid] = hours_by_user.get(ts_uid, 0.0) + amt
                if ts.project_id:
                    key = (ts.project_id.id, ts_uid)
                    hours_by_project_user[key] = hours_by_project_user.get(key, 0.0) + amt

        # 5. Risks & Client Actions
        all_risks = RiskIssue.search([('project_id', 'in', all_projects.ids)])
        open_risks_all = all_risks.filtered(lambda r: r.status in ('open', 'in_progress'))
        if risk_severity and risk_severity != 'all':
            open_risks_all = open_risks_all.filtered(lambda r: r.severity == risk_severity)

        all_client_actions = ClientAction.search([('project_id', 'in', all_projects.ids)])
        pending_ca_all = all_client_actions.filtered(lambda c: not c.is_done and c.status in ('pending', 'in_progress'))

        # 6. Apply Individual vs Team Scope
        if mode == 'individual' and selected_user_id:
            scoped_tasks = all_tasks.filtered(lambda t: selected_user_id in t.user_ids.ids)
            scoped_proj_ids = set(scoped_tasks.mapped('project_id').ids)
            for p in all_projects:
                if p.user_id.id == selected_user_id or (
                    hasattr(p, 'x_assigned_user_ids') and selected_user_id in p.x_assigned_user_ids.ids
                ):
                    scoped_proj_ids.add(p.id)
            scoped_projects = all_projects.filtered(lambda p: p.id in scoped_proj_ids)
            scoped_risks = open_risks_all.filtered(
                lambda r: r.assigned_user_id.id == selected_user_id or (r.task_id and r.task_id.id in scoped_tasks.ids)
            )
            scoped_client_actions = pending_ca_all.filtered(
                lambda c: c.project_id.id in scoped_proj_ids and (not c.task_id or c.task_id.id in scoped_tasks.ids)
            )
            total_logged_hours = round(hours_by_user.get(selected_user_id, 0.0), 1)
        else:
            scoped_tasks = all_tasks
            scoped_projects = all_projects
            scoped_risks = open_risks_all
            scoped_client_actions = pending_ca_all
            total_logged_hours = round(sum(hours_by_project.values()), 1)

        # 7. Core Task Classification (Exact Integer Counts)
        main_tasks = scoped_tasks.filtered(lambda t: not t.parent_id)
        subtasks = scoped_tasks.filtered(lambda t: bool(t.parent_id))

        completed_tasks = scoped_tasks.filtered(_is_task_done)
        cancelled_tasks = scoped_tasks.filtered(_is_task_cancelled)
        not_completed_tasks = scoped_tasks.filtered(lambda t: not _is_task_done(t) and not _is_task_cancelled(t))
        overdue_tasks = scoped_tasks.filtered(lambda t: _is_task_overdue(t, today_date))
        rework_tasks = scoped_tasks.filtered(_is_task_rework)

        active_denom = max(1, len(not_completed_tasks) + len(completed_tasks))
        overdue_pct = round(len(overdue_tasks) * 100.0 / active_denom, 1) if (not_completed_tasks or completed_tasks) else 0.0
        rework_pct = round(len(rework_tasks) * 100.0 / active_denom, 1) if (not_completed_tasks or completed_tasks) else 0.0
        high_risks_count = len(scoped_risks.filtered(lambda r: r.severity == 'high'))

        # Trend deltas (last 7 days vs prior 7 days)
        week_ago = today_date - timedelta(days=7)
        two_weeks_ago = today_date - timedelta(days=14)
        week_ago_dt = datetime.combine(week_ago, datetime.min.time())
        two_weeks_ago_dt = datetime.combine(two_weeks_ago, datetime.min.time())
        new_tasks_cur = len(scoped_tasks.filtered(lambda t: t.create_date and t.create_date >= week_ago_dt))
        new_tasks_prev = len(scoped_tasks.filtered(lambda t: t.create_date and two_weeks_ago_dt <= t.create_date < week_ago_dt))
        hours_cur = sum(
            float(ts.unit_amount or 0.0) for ts in all_timesheets
            if ts.date and ts.date >= week_ago and (
                mode != 'individual' or not selected_user_id
                or (ts.user_id and ts.user_id.id == selected_user_id)
                or (ts.employee_id and ts.employee_id.user_id and ts.employee_id.user_id.id == selected_user_id)
            )
        )
        hours_prev = sum(
            float(ts.unit_amount or 0.0) for ts in all_timesheets
            if ts.date and two_weeks_ago <= ts.date < week_ago and (
                mode != 'individual' or not selected_user_id
                or (ts.user_id and ts.user_id.id == selected_user_id)
                or (ts.employee_id and ts.employee_id.user_id and ts.employee_id.user_id.id == selected_user_id)
            )
        )

        # Overdue aging buckets
        aging_buckets = {
            '1_3': {'key': '1_3', 'label': '1–3 days', 'count': 0, 'task_ids': [], 'color': 'amber'},
            '4_7': {'key': '4_7', 'label': '4–7 days', 'count': 0, 'task_ids': [], 'color': 'orange'},
            '8_plus': {'key': '8_plus', 'label': '> 7 days', 'count': 0, 'task_ids': [], 'color': 'red'},
        }
        for t in overdue_tasks:
            dl = _to_date(t.date_deadline) or _to_date(getattr(t, 'end_date', None))
            d_late = (today_date - dl).days if dl else 0
            b_key = '1_3' if d_late <= 3 else ('4_7' if d_late <= 7 else '8_plus')
            aging_buckets[b_key]['count'] += 1
            aging_buckets[b_key]['task_ids'].append(t.id)
        overdue_aging = [aging_buckets['1_3'], aging_buckets['4_7'], aging_buckets['8_plus']]

        kpis = {
            'total_projects': len(scoped_projects),
            'total_tasks': len(scoped_tasks),
            'main_tasks': len(main_tasks),
            'subtasks': len(subtasks),
            'completed_tasks': len(completed_tasks),
            'completed_main': len(completed_tasks.filtered(lambda t: not t.parent_id)),
            'completed_sub': len(completed_tasks.filtered(lambda t: bool(t.parent_id))),
            'not_completed_tasks': len(not_completed_tasks),
            'not_completed_main': len(not_completed_tasks.filtered(lambda t: not t.parent_id)),
            'not_completed_sub': len(not_completed_tasks.filtered(lambda t: bool(t.parent_id))),
            'overdue_tasks': len(overdue_tasks),
            'overdue_main': len(overdue_tasks.filtered(lambda t: not t.parent_id)),
            'overdue_sub': len(overdue_tasks.filtered(lambda t: bool(t.parent_id))),
            'overdue_pct': overdue_pct,
            'overdue_alert': 'red' if overdue_pct > 15 else ('amber' if overdue_pct > 10 else 'neutral'),
            'logged_hours': total_logged_hours,
            'hours_trend': round(hours_cur - hours_prev, 1),
            'new_tasks_trend': new_tasks_cur - new_tasks_prev,
            'client_pending_count': len(scoped_client_actions),
            'open_risks_count': len(scoped_risks),
            'high_risks_count': high_risks_count,
            'risk_alert': 'red' if high_risks_count > 0 else ('amber' if len(scoped_risks) > 0 else 'neutral'),
            'rework_count': len(rework_tasks),
            'rework_pct': rework_pct,
            'rework_alert': 'red' if rework_pct > 10 else ('amber' if rework_pct > 5 else 'neutral'),
            'cancelled_count': len(cancelled_tasks),
            'scoped_task_ids': scoped_tasks.ids,
            'completed_task_ids': completed_tasks.ids,
            'not_completed_task_ids': not_completed_tasks.ids,
            'overdue_task_ids': overdue_tasks.ids,
            'rework_task_ids': rework_tasks.ids,
            'cancelled_task_ids': cancelled_tasks.ids,
        }

        # 8. SDLC Breakdown (Exact integer counts + bottleneck tracking)
        sdlc_map = {
            key: {
                'key': key, 'label': label, 'color': color,
                'all': 0, 'main': 0, 'sub': 0,
                'overdue_count': 0, 'total_days_late': 0, 'avg_days_late': 0.0,
                'task_ids': [], 'main_ids': [], 'sub_ids': [],
            }
            for key, label, color in SDLC_PHASES
        }
        for t in scoped_tasks:
            pk = _resolve_sdlc_phase(t)
            bucket = sdlc_map[pk]
            bucket['all'] += 1
            bucket['task_ids'].append(t.id)
            if t.parent_id:
                bucket['sub'] += 1
                bucket['sub_ids'].append(t.id)
            else:
                bucket['main'] += 1
                bucket['main_ids'].append(t.id)
            if _is_task_overdue(t, today_date):
                dl = _to_date(t.date_deadline) or _to_date(getattr(t, 'end_date', None))
                bucket['overdue_count'] += 1
                bucket['total_days_late'] += (today_date - dl).days if dl else 0
        sdlc_breakdown = []
        for k, _, _ in SDLC_PHASES:
            b = sdlc_map[k]
            if b['overdue_count']:
                b['avg_days_late'] = round(b['total_days_late'] / b['overdue_count'], 1)
            sdlc_breakdown.append(b)
        bottleneck_candidates = [b for b in sdlc_breakdown if b['overdue_count'] > 0]
        sdlc_bottleneck = (
            max(bottleneck_candidates, key=lambda b: (b['overdue_count'], b['avg_days_late']))
            if bottleneck_candidates
            else None
        )

        # 9. Tasks by Stage (Exact integer counts — NO percentages)
        stage_map = {
            label: {'label': label, 'color': color, 'total': 0, 'main': 0, 'sub': 0, 'task_ids': []}
            for label, color in STAGE_BUCKETS
        }
        for t in scoped_tasks:
            sb = _resolve_stage_bucket(t)
            entry = stage_map[sb]
            entry['total'] += 1
            entry['task_ids'].append(t.id)
            if t.parent_id:
                entry['sub'] += 1
            else:
                entry['main'] += 1
        tasks_by_stage = [stage_map[label] for label, _ in STAGE_BUCKETS]

        # 10. Team Workspace & Individual Performance Matrix
        capacity_hours = 40.0 if date_filter == 'week' else (160.0 if date_filter == 'month' else (480.0 if date_filter == 'quarter' else 160.0))
        team_workspace = []
        for u in team_users:
            u_tasks = all_tasks.filtered(lambda t: u.id in t.user_ids.ids)
            u_main = u_tasks.filtered(lambda t: not t.parent_id)
            u_sub = u_tasks.filtered(lambda t: bool(t.parent_id))
            u_done = u_tasks.filtered(_is_task_done)
            u_cancel = u_tasks.filtered(_is_task_cancelled)
            u_open = u_tasks.filtered(lambda t: not _is_task_done(t) and not _is_task_cancelled(t))
            u_overdue = u_tasks.filtered(lambda t: _is_task_overdue(t, today_date))
            u_rework = u_tasks.filtered(_is_task_rework)
            u_risks = open_risks_all.filtered(lambda r: r.assigned_user_id.id == u.id)
            u_proj_ids = set(u_tasks.mapped('project_id').ids)
            for p in all_projects:
                if p.user_id.id == u.id:
                    u_proj_ids.add(p.id)
            u_hours = round(hours_by_user.get(u.id, 0.0), 1)
            util_pct = min(100, round(u_hours * 100.0 / capacity_hours)) if capacity_hours else 0
            team_workspace.append({
                'user_id': u.id,
                'name': u.name,
                'initials': _initials(u.name),
                'job_title': (u.employee_id.job_title if getattr(u, 'employee_id', False) and u.employee_id.job_title else 'Engineer'),
                'projects_count': len(u_proj_ids),
                'total_tasks': len(u_tasks),
                'main_tasks': len(u_main),
                'subtasks': len(u_sub),
                'completed': len(u_done),
                'not_completed': len(u_open),
                'overdue': len(u_overdue),
                'rework': len(u_rework),
                'cancelled': len(u_cancel),
                'open_risks': len(u_risks),
                'logged_hours': u_hours,
                'utilization_pct': util_pct,
            })

        # 11. Project Portfolio & Individual Distribution (+ RAG Health)
        status_labels = dict(Project._fields['x_project_status'].selection) if 'x_project_status' in Project._fields else {}
        project_portfolio = []
        rag_counts = {'green': 0, 'amber': 0, 'red': 0}
        for p in scoped_projects:
            p_tasks = scoped_tasks.filtered(lambda t: t.project_id.id == p.id)
            p_main = p_tasks.filtered(lambda t: not t.parent_id)
            p_sub = p_tasks.filtered(lambda t: bool(t.parent_id))
            p_done = p_tasks.filtered(_is_task_done)
            p_cancel = p_tasks.filtered(_is_task_cancelled)
            p_open = p_tasks.filtered(lambda t: not _is_task_done(t) and not _is_task_cancelled(t))
            p_overdue = p_tasks.filtered(lambda t: _is_task_overdue(t, today_date))
            p_rework = p_tasks.filtered(_is_task_rework)
            p_risks = scoped_risks.filtered(lambda r: r.project_id.id == p.id)
            p_high_risks = p_risks.filtered(lambda r: r.severity == 'high')
            p_ca = scoped_client_actions.filtered(lambda c: c.project_id.id == p.id)

            p_rework_rate = (len(p_rework) * 100.0 / max(1, len(p_tasks))) if p_tasks else 0.0
            if len(p_high_risks) >= 1 or len(p_overdue) >= 3 or p_rework_rate > 15:
                health_key, health_label = 'red', 'Critical'
            elif len(p_overdue) >= 1 or len(p_risks) >= 1 or p_rework_rate > 5 or len(p_ca) >= 2:
                health_key, health_label = 'amber', 'At Risk'
            else:
                health_key, health_label = 'green', 'On Track'
            rag_counts[health_key] += 1

            dist_counter = {}
            for t in p_tasks:
                for u in t.user_ids:
                    if u.id not in dist_counter:
                        dist_counter[u.id] = {
                            'user_id': u.id, 'name': u.name,
                            'initials': _initials(u.name), 'task_count': 0,
                        }
                    dist_counter[u.id]['task_count'] += 1
            member_distribution = sorted(dist_counter.values(), key=lambda x: (-x['task_count'], x['name']))

            p_hours = (
                round(hours_by_project_user.get((p.id, selected_user_id), 0.0), 1)
                if mode == 'individual' and selected_user_id
                else round(hours_by_project.get(p.id, 0.0), 1)
            )

            project_portfolio.append({
                'id': p.id,
                'name': p.name,
                'owner_name': p.user_id.name if p.user_id else 'Unassigned',
                'status_key': getattr(p, 'x_project_status', 'in_progress') or 'in_progress',
                'status_label': status_labels.get(getattr(p, 'x_project_status', ''), 'In Progress'),
                'total_tasks': len(p_tasks),
                'main_tasks': len(p_main),
                'subtasks': len(p_sub),
                'completed': len(p_done),
                'not_completed': len(p_open),
                'overdue': len(p_overdue),
                'rework': len(p_rework),
                'cancelled': len(p_cancel),
                'open_risks': len(p_risks),
                'client_pending': len(p_ca),
                'logged_hours': p_hours,
                'health_key': health_key,
                'health_label': health_label,
                'member_distribution': member_distribution,
            })

        # 12. Governance Drill-Down Lists
        sdlc_label_map = {k: l for k, l, _ in SDLC_PHASES}

        def _serialize_task(t):
            deadline = _to_date(t.date_deadline) or _to_date(getattr(t, 'end_date', None))
            days_late = (today_date - deadline).days if (deadline and deadline < today_date) else 0
            return {
                'id': t.id,
                'name': t.name,
                'project_id': t.project_id.id if t.project_id else False,
                'project_name': t.project_id.name if t.project_id else '-',
                'is_subtask': bool(t.parent_id),
                'assignees': ', '.join(t.user_ids.mapped('name')) or 'Unassigned',
                'stage': t.stage_id.name if t.stage_id else _resolve_stage_bucket(t),
                'sdlc_phase': sdlc_label_map.get(_resolve_sdlc_phase(t), 'Planning'),
                'deadline': deadline.strftime('%Y-%m-%d') if deadline else '-',
                'days_late': days_late,
                'logged_hours': round(hours_by_task.get(t.id, 0.0), 1),
            }

        governance_lists = {
            'overdue': [_serialize_task(t) for t in overdue_tasks.sorted(key=lambda t: _to_date(t.date_deadline) or today_date)],
            'client_actions': [
                {
                    'id': c.id,
                    'name': c.name,
                    'project_id': c.project_id.id,
                    'project_name': c.project_id.name,
                    'task_name': c.task_id.name if c.task_id else '-',
                    'contact': c.assigned_partner_id.name if c.assigned_partner_id else 'Client',
                    'due_date': c.date_due.strftime('%Y-%m-%d') if c.date_due else '-',
                    'status': dict(ClientAction._fields['status'].selection).get(c.status, c.status),
                    'is_late': bool(c.date_due and c.date_due < today_date),
                }
                for c in scoped_client_actions
            ],
            'risks': [
                {
                    'id': r.id,
                    'name': r.name,
                    'project_id': r.project_id.id,
                    'project_name': r.project_id.name,
                    'type': dict(RiskIssue._fields['type'].selection).get(r.type, r.type),
                    'severity': r.severity,
                    'severity_label': dict(RiskIssue._fields['severity'].selection).get(r.severity, r.severity),
                    'status': dict(RiskIssue._fields['status'].selection).get(r.status, r.status),
                    'owner': r.assigned_user_id.name if r.assigned_user_id else 'Unassigned',
                    'target_date': r.target_date.strftime('%Y-%m-%d') if r.target_date else '-',
                }
                for r in scoped_risks
            ],
            'rework': [_serialize_task(t) for t in rework_tasks],
            'cancelled': [_serialize_task(t) for t in cancelled_tasks],
        }

        # 13. Needs Attention Today (Top 5 Priority Blockers)
        attention_items = []
        for r in scoped_risks.filtered(lambda x: x.severity == 'high'):
            attention_items.append({
                'kind': 'risk',
                'id': r.id,
                'title': r.name,
                'subtitle': r.project_id.name if r.project_id else '-',
                'badge': 'High Risk',
                'severity': 'red',
            })
        for c in scoped_client_actions:
            if c.date_due and (today_date - c.date_due).days > 5:
                attention_items.append({
                    'kind': 'client_action',
                    'id': c.id,
                    'title': c.name,
                    'subtitle': c.project_id.name if c.project_id else '-',
                    'badge': f'Client Pending ({(today_date - c.date_due).days}d)',
                    'severity': 'amber',
                })
        for t in overdue_tasks.sorted(key=lambda x: _to_date(x.date_deadline) or today_date):
            dl = _to_date(t.date_deadline) or _to_date(getattr(t, 'end_date', None))
            d_late = (today_date - dl).days if dl else 0
            if d_late > 7:
                attention_items.append({
                    'kind': 'task',
                    'id': t.id,
                    'title': t.name,
                    'subtitle': t.project_id.name if t.project_id else '-',
                    'badge': f'{d_late}d Overdue',
                    'severity': 'red',
                })
        needs_attention = attention_items[:5]

        return {
            'mode': mode,
            'selected_user_id': selected_user_id,
            'selected_project_id': selected_project_id,
            'risk_severity': risk_severity,
            'project_options': project_options,
            'current_user_id': user.id,
            'current_user_name': user.name,
            'date_filter': date_filter,
            'team_members': team_members_meta,
            'kpis': kpis,
            'rag_counts': rag_counts,
            'overdue_aging': overdue_aging,
            'sdlc_breakdown': sdlc_breakdown,
            'sdlc_bottleneck': sdlc_bottleneck,
            'needs_attention': needs_attention,
            'tasks_by_stage': tasks_by_stage,
            'team_workspace': team_workspace,
            'project_portfolio': project_portfolio,
            'governance_lists': governance_lists,
        }
