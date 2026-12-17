from datetime import date, datetime
from odoo import models, fields, api
from odoo.exceptions import AccessError

INTERNAL_SDLC_STAGES = (
    ('New', 1, False),
    ('In Progress', 2, False),
    ('Done', 3, True),
    ('Cancelled', 4, True),
)

TECHNICAL_SDLC_STAGES = (
    ('Planning', 1, False),
    ('Requirement Analysis', 2, False),
    ('In Development', 3, False),
    ('Testing & Review', 4, False),
    ('Rework', 5, False),
    ('Implemented', 6, True),
    ('On Hold', 7, False),
    ('Cancelled', 8, True),
)


class ProjectProject(models.Model):
    _inherit = 'project.project'

    x_project_status = fields.Selection(
        selection=[
            ('new', 'New'),
            ('in_progress', 'In Progress'),
            ('on_hold', 'On Hold'),
            ('done', 'Done'),
            ('cancelled', 'Cancelled'),
        ],
        string='Project Status',
        default='new',
        required=True,
        tracking=True,
    )

    x_project_type = fields.Selection(
        selection=[
            ('client', 'Client Project'),
            ('internal', 'Internal Project'),
            ('technical', 'Technical Project'),
        ],
        string='Project Type',
        default='client',
        required=True,
        tracking=True,
    )

    x_risk_issue_ids = fields.One2many(
        'project.risk.issue',
        'project_id',
        string='Risks & Issues',
    )

    x_client_action_ids = fields.One2many(
        'project.client.action',
        'project_id',
        string='Client Pending Actions',
    )

    x_internal_request_ids = fields.One2many(
        'project.internal.request',
        'project_id',
        string='Requests',
    )

    x_assigned_user_ids = fields.Many2many(
        'res.users',
        string='Users Assigned to Any Task',
        compute='_compute_x_assigned_user_ids',
        search='_search_x_assigned_user_ids',
        compute_sudo=True,
        help=(
            "Technical field used for visibility/access rules only. "
            "Holds every user assigned to at least one task in this "
            "project, regardless of the task's current stage."
        ),
    )

    def _compute_x_assigned_user_ids(self):
        # Computed via batch project.task search rather than an N+1 loop,
        # dramatically speeding up project search and list views.
        Task = self.env['project.task'].sudo().with_context(active_test=False)
        all_tasks = Task.search([('project_id', 'in', self.ids)])
        users_by_project = {}
        for task in all_tasks:
            pid = task.project_id.id
            if pid not in users_by_project:
                users_by_project[pid] = self.env['res.users']
            users_by_project[pid] |= task.user_ids
        for project in self:
            project.x_assigned_user_ids = users_by_project.get(project.id, self.env['res.users'])

    def _search_x_assigned_user_ids(self, operator, value):
        # Allows this field to be used inside an ir.rule domain (rules
        # need a searchable field, not just a computed one).
        Task = self.env['project.task'].sudo().with_context(active_test=False)
        matching_tasks = Task.search([('user_ids', operator, value)])
        return [('id', 'in', matching_tasks.project_id.ids)]

    @api.model
    def _register_hook(self):
        super()._register_hook()
        self._ensure_project_type_selection()

    def init(self):
        super().init()
        self._ensure_project_type_selection()

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields=allfields, attributes=attributes)
        if 'x_project_type' in res:
            selection = res['x_project_type'].get('selection')
            if selection:
                keys = [k for k, _ in selection]
                if 'technical' not in keys:
                    selection.append(('technical', 'Technical Project'))
        return res

    @api.model
    def _ensure_project_type_selection(self):
        try:
            cr = self.env.cr
            cr.execute("SELECT id FROM ir_model_fields WHERE model = 'project.project' AND name = 'x_project_type'")
            row = cr.fetchone()
            if not row:
                return
            field_id = row[0]
            cr.execute("SELECT id FROM ir_model_fields_selection WHERE field_id = %s AND value = 'technical'", (field_id,))
            sel = cr.fetchone()
            if not sel:
                import json
                name_json = json.dumps({'en_US': 'Technical Project'})
                cr.execute("""
                    INSERT INTO ir_model_fields_selection (field_id, value, name, sequence)
                    VALUES (%s, 'technical', %s::jsonb, 2)
                    RETURNING id
                """, (field_id, name_json))
                sel_id = cr.fetchone()[0]
                cr.execute("""
                    INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                    VALUES ('selection__project_project__x_project_type__technical', 'project_dashboard_v19c', 'ir.model.fields.selection', %s, false)
                    ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
                """, (sel_id,))
        except Exception:
            pass

    @api.model_create_multi
    def create(self, vals_list):
        # Client projects keep the existing four standard task stages.
        fixed_stage_xmlids = [
            'project_dashboard_v19c.project_stage_new',
            'project_dashboard_v19c.project_stage_in_progress',
            'project_dashboard_v19c.project_stage_done',
            'project_dashboard_v19c.project_stage_cancelled',
        ]
        fixed_stage_ids = []
        for xmlid in fixed_stage_xmlids:
            stage = self.env.ref(xmlid, raise_if_not_found=False)
            if stage:
                fixed_stage_ids.append(stage.id)
        if fixed_stage_ids:
            stage_cmd = [(6, 0, fixed_stage_ids)]
            for vals in vals_list:
                project_type = vals.get('x_project_type', self.env.context.get('default_x_project_type', 'client'))
                if project_type == 'client' and not vals.get('type_ids'):
                    vals['type_ids'] = stage_cmd
                if project_type == 'client':
                    vals['allow_milestones'] = True
        
        projects = super().create(vals_list)

        # Keep internal stages and technical SDLC stages separate by project.
        projects.filtered(lambda project: project.x_project_type == 'internal')._ensure_internal_sdlc_stages()
        projects.filtered(lambda project: project.x_project_type == 'technical')._ensure_technical_sdlc_stages()
        
        milestones_to_create = []
        for project in projects:
            if project.x_project_type == 'client':
                default_milestones = [
                    {'name': 'Preparation', 'sequence': 10},
                    {'name': 'Blueprint', 'sequence': 20},
                    {'name': 'Realization', 'sequence': 30},
                    {'name': 'Testing', 'sequence': 40},
                    {'name': 'Go-Live', 'sequence': 50},
                ]
                for ms in default_milestones:
                    ms['project_id'] = project.id
                    milestones_to_create.append(ms)
        
        if milestones_to_create:
            self.env['project.milestone'].create(milestones_to_create)
            
        return projects

    def write(self, vals):
        res = super().write(vals)
        if vals.get('x_project_type') == 'internal':
            self._ensure_internal_sdlc_stages()
        if vals.get('x_project_type') == 'technical':
            self._ensure_technical_sdlc_stages()
        if vals.get('x_project_type') == 'client':
            # Create milestones if not already present
            milestones_to_create = []
            for project in self:
                if not self.env['project.milestone'].search_count([('project_id', '=', project.id)]):
                    default_milestones = [
                        {'name': 'Preparation', 'sequence': 10},
                        {'name': 'Blueprint', 'sequence': 20},
                        {'name': 'Realization', 'sequence': 30},
                        {'name': 'Testing', 'sequence': 40},
                        {'name': 'Go-Live', 'sequence': 50},
                    ]
                    for ms in default_milestones:
                        ms['project_id'] = project.id
                        milestones_to_create.append(ms)
            if milestones_to_create:
                self.env['project.milestone'].create(milestones_to_create)
        return res

    def _ensure_internal_sdlc_stages(self):
        Stage = self.env['project.task.type'].sudo()
        stage_names = [name for name, _sequence, _fold in INTERNAL_SDLC_STAGES]
        for project in self.filtered(lambda record: record.x_project_type == 'internal'):
            linked_stages = Stage.search([
                ('project_ids', '=', project.id),
                ('name', 'in', stage_names),
            ])
            # Reuse only stages dedicated to this project. Shared standard
            # stages such as New/Done must not leak between client projects.
            linked_stages = linked_stages.filtered(lambda stage: stage.project_ids.ids == [project.id])
            stages_by_name = {stage.name: stage for stage in linked_stages}
            stages = Stage.browse()
            for name, sequence, fold in INTERNAL_SDLC_STAGES:
                stage = stages_by_name.get(name)
                if not stage:
                    stage = Stage.create({
                        'name': name,
                        'sequence': sequence,
                        'fold': fold,
                        'user_id': False,
                        'project_ids': [(6, 0, [project.id])],
                    })
                stages |= stage

            # Move tasks from the previous multi-phase workflow into the
            # corresponding stage before replacing the project's stage bar.
            legacy_names = [
                'Planning', 'Requirement Analysis', 'In Development',
                'Testing & Review', 'Rework', 'Implemented', 'On Hold',
                'New', 'Done',
            ]
            legacy_stages = Stage.search([
                ('project_ids', '=', project.id),
                ('name', 'in', legacy_names),
            ])
            # Include shared standard stages used by existing tasks even if
            # they are no longer listed in the project's type_ids.
            legacy_stages |= Stage.search([
                ('user_id', '=', False),
                ('name', 'in', ['New', 'Done']),
            ])
            if legacy_stages:
                Task = self.env['project.task'].sudo().with_context(active_test=False)
                project_tasks = Task.search([
                    '&', '|',
                    ('project_id', '=', project.id),
                    ('parent_id.project_id', '=', project.id),
                    ('stage_id', 'in', legacy_stages.ids),
                ])
                stage_by_name = {stage.name.strip().lower(): stage for stage in stages}
                in_progress_names = {
                    'requirement analysis', 'in development', 'testing & review',
                    'rework', 'on hold', 'in progress',
                }
                for legacy in legacy_stages:
                    old_name = legacy.name.strip().lower()
                    if old_name == 'new' or old_name == 'planning':
                        target_name = 'New'
                    elif old_name in ('done', 'implemented'):
                        target_name = 'Done'
                    elif old_name == 'cancelled':
                        target_name = 'Cancelled'
                    elif old_name in in_progress_names:
                        target_name = 'In Progress'
                    else:
                        continue
                    target = stage_by_name.get(target_name.lower())
                    if target:
                        project_tasks.filtered(lambda task: task.stage_id == legacy).write({'stage_id': target.id})

            project.sudo().write({'type_ids': [(6, 0, stages.ids)]})

    def _ensure_technical_sdlc_stages(self):
        Stage = self.env['project.task.type'].sudo()
        for project in self.filtered(lambda record: record.x_project_type == 'technical'):
            linked_stages = Stage.search([
                ('project_ids', '=', project.id),
                ('name', 'in', [name for name, _sequence, _fold in TECHNICAL_SDLC_STAGES]),
            ]).filtered(lambda stage: stage.project_ids.ids == [project.id])
            stages_by_name = {stage.name: stage for stage in linked_stages}
            stages = Stage.browse()
            for name, sequence, fold in TECHNICAL_SDLC_STAGES:
                stage = stages_by_name.get(name)
                if not stage:
                    stage = Stage.create({
                        'name': name,
                        'sequence': sequence,
                        'fold': fold,
                        'user_id': False,
                        'project_ids': [(6, 0, [project.id])],
                    })
                stages |= stage
            project.sudo().write({'type_ids': [(6, 0, stages.ids)]})


    def _sync_project_status(self):
        """Auto-update x_project_status based on task completion.

        Rules (never touches Cancelled):
        - No tasks at all          → 'new'
        - Some tasks, none Done    → 'in_progress'
        - Some tasks, some Done    → 'in_progress'
        - All tasks Done/Cancelled → 'done'
        """
        for project in self:
            # Never auto-change a Cancelled project
            if project.x_project_status == 'cancelled':
                continue

            Task = self.env['project.task'].sudo()
            # Only count parent tasks (not subtasks) to avoid double-counting
            tasks = Task.search([
                ('project_id', '=', project.id),
                ('parent_id', '=', False),
            ])

            if not tasks:
                # No tasks yet — keep/set to New
                if project.x_project_status != 'new':
                    project.write({'x_project_status': 'new'})
                continue

            if project.x_project_type in ('internal', 'technical'):
                stage_names = [(task.stage_id.name or 'New').strip().lower() for task in tasks]
                all_cancelled = all(name in ('cancelled', 'canceled') for name in stage_names)
                all_on_hold = all(name in ('on hold', 'on-hold') for name in stage_names)
                all_new = all(name in ('new', 'planning') for name in stage_names)
                terminal = [
                    name in ('done', 'implemented', 'cancelled', 'canceled') or task.is_closed
                    for task, name in zip(tasks, stage_names)
                ]
                if all_cancelled:
                    new_status = 'cancelled'
                elif all(terminal):
                    new_status = 'done'
                elif all_on_hold:
                    new_status = 'on_hold'
                elif all_new:
                    new_status = 'new'
                else:
                    new_status = 'in_progress'
                if project.x_project_status != new_status:
                    project.write({'x_project_status': new_status})
                continue

            terminal_stages = {'Done', 'Cancelled'}
            active_tasks = tasks.filtered(
                lambda t: t.stage_id.name not in terminal_stages
            )
            done_tasks = tasks.filtered(
                lambda t: t.stage_id.name == 'Done'
            )

            if len(done_tasks) == len(tasks):
                # All tasks are Done
                new_status = 'done'
            else:
                # At least one task is still active
                new_status = 'in_progress'

            if project.x_project_status != new_status:
                project.write({'x_project_status': new_status})

    def action_set_status_new(self):
        self.write({'x_project_status': 'new'})

    def action_set_status_in_progress(self):
        self.write({'x_project_status': 'in_progress'})

    def action_set_status_done(self):
        self.write({'x_project_status': 'done'})

    def action_set_status_cancelled(self):
        self.write({'x_project_status': 'cancelled'})

    def action_set_status_on_hold(self):
        self.write({'x_project_status': 'on_hold'})

    @api.model
    def get_team_workspaces_data(self):
        """Return executive workspace data for project owners / engineers."""
        if not (self.env.user.has_group('project.group_project_manager') or self.env.user.has_group('project.group_project_user') or self.env.is_admin()):
            raise AccessError("Only Project team members can access team workspaces.")

        Project = self.env["project.project"].sudo()
        Task = self.env["project.task"].sudo()
        Users = self.env["res.users"].sudo()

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

        k_view = self.env.ref('project.view_project_kanban', raise_if_not_found=False)
        s_view = self.env.ref('project.view_project_project_filter', raise_if_not_found=False)
        k_id = k_view.id if k_view else 612
        s_id = s_view.id if s_view else 603

        workspaces = []
        for u in target_users:
            owned_projs = tech_projects.filtered(lambda p: p.user_id.id == u.id)
            u_tasks = tech_tasks.filtered(lambda t: u.id in t.user_ids.ids)
            contrib_projs = (u_tasks.mapped('project_id') | u_tasks.mapped('parent_id.project_id')).filtered(bool)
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
