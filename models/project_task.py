import logging
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from datetime import datetime

_logger = logging.getLogger(__name__)

SDLC_PHASE_SELECTION = [
    ('planning', 'Planning'),
    ('requirement_analysis', 'Requirement Analysis'),
    ('in_development', 'In Development'),
    ('testing_review', 'Testing & Review'),
    ('rework', 'Rework'),
    ('implemented', 'Implemented'),
    ('on_hold', 'On Hold'),
    ('cancelled', 'Cancelled'),
]


class ProjectTask(models.Model):
    _inherit = 'project.task'

    start_date = fields.Date(string='Start Date')
    end_date = fields.Date(string='Planned End Date', help='Planned end date for the task')
    completed_date = fields.Date(string='Completed Date')

    x_sdlc_phase = fields.Selection(
        selection=SDLC_PHASE_SELECTION,
        string='SDLC Phase',
        default='planning',
        tracking=True,
    )

    x_is_overdue = fields.Boolean(
        string='Is Overdue',
        compute='_compute_x_is_overdue',
        store=True,
    )
    x_project_type = fields.Selection(related='project_id.x_project_type', store=True)
    client_action_ids = fields.One2many(
        'project.client.action', 'task_id', string='Client Actions'
    )
    risk_issue_ids = fields.One2many(
        'project.risk.issue', 'task_id', string='Risks and Issues'
    )
    project_internal_request_ids = fields.One2many(
        related='project_id.x_internal_request_ids',
        string='Project Requests',
        readonly=False,
    )

    # ── Plan vs Actual performance indicators (Main Task) ──
    x_planned_duration_days = fields.Integer(
        string='Planned Duration (Days)',
        compute='_compute_plan_vs_actual',
        help='Planned duration in days from Start Date to Planned End Date.',
    )
    x_actual_duration_days = fields.Integer(
        string='Actual Duration (Days)',
        compute='_compute_plan_vs_actual',
        help='Elapsed days from Start Date to Completed Date (or today if active).',
    )
    x_schedule_variance_days = fields.Integer(
        string='Schedule Variance (Days)',
        compute='_compute_plan_vs_actual',
        help='Schedule variance: completed_date - planned_end_date.',
    )
    x_schedule_variance_display = fields.Char(
        string='Schedule Variance',
        compute='_compute_plan_vs_actual',
    )
    x_schedule_status = fields.Selection(
        selection=[
            ('ahead', 'Ahead of Schedule'),
            ('on_time', 'On Time'),
            ('delayed', 'Delayed / Overdue'),
            ('in_progress', 'On Track'),
            ('not_started', 'Not Started'),
        ],
        string='Schedule Status',
        compute='_compute_plan_vs_actual',
    )
    x_subtasks_completion_ratio = fields.Char(
        string='Subtasks Progress',
        compute='_compute_plan_vs_actual',
    )

    @api.model
    def _find_stage_for_sdlc_phase(self, phase, project_id=None):
        if not phase:
            return False
        keywords = {
            'planning': ['planning', 'plan', 'new', 'to do'],
            'requirement_analysis': ['requirement analysis', 'requirement', 'analysis'],
            'in_development': ['in development', 'development', 'dev', 'in progress'],
            'testing_review': ['testing & review', 'testing', 'review'],
            'rework': ['rework', 're-work'],
            'implemented': ['implemented', 'done', 'completed'],
            'on_hold': ['on hold', 'hold', 'paused'],
            'cancelled': ['cancelled', 'canceled'],
        }.get(phase, [phase])

        ProjectTaskType = self.env['project.task.type']
        if project_id:
            for kw in keywords:
                st = ProjectTaskType.search([('project_ids', 'in', [project_id]), ('name', '=ilike', kw)], limit=1)
                if st:
                    return st
            for kw in keywords:
                st = ProjectTaskType.search([('project_ids', 'in', [project_id]), ('name', 'ilike', kw)], limit=1)
                if st:
                    return st

        for kw in keywords:
            st = ProjectTaskType.search([('name', '=ilike', kw)], limit=1)
            if st:
                return st
        for kw in keywords:
            st = ProjectTaskType.search([('name', 'ilike', kw)], limit=1)
            if st:
                return st
        return False

    @api.model
    def _get_sdlc_phase_from_stage(self, stage_name):
        if not stage_name:
            return 'planning'
        s_lower = stage_name.lower().strip()
        if 'implement' in s_lower or 'done' in s_lower or 'complet' in s_lower:
            return 'implemented'
        if 'cancel' in s_lower:
            return 'cancelled'
        if 'hold' in s_lower or 'pause' in s_lower:
            return 'on_hold'
        if 'rework' in s_lower or 're-work' in s_lower:
            return 'rework'
        if 'test' in s_lower or 'review' in s_lower:
            return 'testing_review'
        if 'dev' in s_lower or 'progress' in s_lower:
            return 'in_development'
        if 'requirement' in s_lower or 'analysis' in s_lower:
            return 'requirement_analysis'
        return 'planning'

    @api.model
    def _get_state_from_sdlc_phase(self, phase):
        if phase == 'implemented':
            return '1_done'
        if phase == 'cancelled':
            return '1_canceled'
        if phase == 'on_hold':
            return '04_waiting_normal'
        return '01_in_progress'

    @api.onchange('x_sdlc_phase')
    def _onchange_x_sdlc_phase_sync(self):
        if self.x_sdlc_phase:
            proj_id = self.project_id.id or (self.parent_id.project_id.id if self.parent_id else False)
            stage = self._find_stage_for_sdlc_phase(self.x_sdlc_phase, proj_id)
            if stage:
                self.stage_id = stage
            self.state = self._get_state_from_sdlc_phase(self.x_sdlc_phase)
            if self.x_sdlc_phase == 'implemented' and not self.completed_date:
                self.completed_date = fields.Date.context_today(self)

    @api.onchange('stage_id')
    def _onchange_stage_id_sync(self):
        if self.stage_id:
            phase = self._get_sdlc_phase_from_stage(self.stage_id.name)
            self.x_sdlc_phase = phase
            if phase == 'implemented':
                self.state = '1_done'
                if not self.completed_date:
                    self.completed_date = fields.Date.context_today(self)
            elif phase == 'cancelled':
                self.state = '1_canceled'
            elif phase == 'on_hold':
                self.state = '04_waiting_normal'
            elif self.state in ('1_done', '1_canceled'):
                self.state = '01_in_progress'

    @api.depends('start_date', 'end_date', 'completed_date', 'child_ids', 'child_ids.state', 'child_ids.x_sdlc_phase', 'child_ids.completed_date')
    def _compute_plan_vs_actual(self):
        today = fields.Date.context_today(self)
        for task in self:
            # 1. Planned duration
            if task.start_date and task.end_date:
                task.x_planned_duration_days = max(0, (task.end_date - task.start_date).days + 1)
            else:
                task.x_planned_duration_days = 0

            # 2. Actual duration
            if task.start_date:
                ref_end = task.completed_date or today
                task.x_actual_duration_days = max(0, (ref_end - task.start_date).days + 1)
            else:
                task.x_actual_duration_days = 0

            # 3. Variance formula: completed_date - planned_end_date (end_date)
            if task.completed_date and task.end_date:
                var_days = (task.completed_date - task.end_date).days
                task.x_schedule_variance_days = var_days
                if var_days < 0:
                    task.x_schedule_variance_display = f"{abs(var_days)}d early"
                    task.x_schedule_status = 'ahead'
                elif var_days == 0:
                    task.x_schedule_variance_display = "On time (0d)"
                    task.x_schedule_status = 'on_time'
                else:
                    task.x_schedule_variance_display = f"+{var_days}d delayed"
                    task.x_schedule_status = 'delayed'
            elif task.end_date and not task.completed_date:
                # Active task: compare today to planned end date
                var_days = (today - task.end_date).days
                task.x_schedule_variance_days = var_days
                if var_days > 0:
                    task.x_schedule_variance_display = f"+{var_days}d overdue"
                    task.x_schedule_status = 'delayed'
                elif var_days == 0:
                    task.x_schedule_variance_display = "Due today"
                    task.x_schedule_status = 'in_progress'
                else:
                    task.x_schedule_variance_display = f"{abs(var_days)}d remaining"
                    task.x_schedule_status = 'in_progress'
            else:
                task.x_schedule_variance_days = 0
                task.x_schedule_variance_display = "—"
                task.x_schedule_status = 'not_started'

            # 4. Subtasks completion ratio
            total_sub = len(task.child_ids)
            if total_sub > 0:
                done_sub = len(task.child_ids.filtered(
                    lambda c: c.completed_date
                    or c.state in ('1_done', '1_canceled')
                    or c.x_sdlc_phase in ('implemented', 'cancelled')
                    or (c.stage_id and c.stage_id.name in ('Implemented', 'Done', 'Cancelled'))
                ))
                pct = round((done_sub * 100.0) / total_sub)
                task.x_subtasks_completion_ratio = f"{done_sub}/{total_sub} ({pct}%)"
            else:
                task.x_subtasks_completion_ratio = "0/0"

    @api.constrains('start_date', 'end_date', 'parent_id', 'project_id')
    def _check_technical_subtask_mandatory_dates(self):
        for task in self:
            # Enforce on all subtasks of Technical projects
            if task.parent_id and task.project_id and task.project_id.x_project_type == 'technical':
                if not task.start_date:
                    raise ValidationError(_("Start Date is mandatory for subtasks in Technical Projects."))
                if not task.end_date:
                    raise ValidationError(_("Planned End Date is mandatory for subtasks in Technical Projects."))
                if task.start_date and task.end_date and task.start_date > task.end_date:
                    raise ValidationError(_("Start Date (%s) cannot be later than Planned End Date (%s).", task.start_date, task.end_date))

    @api.depends('date_deadline', 'stage_id', 'stage_id.name', 'project_id.x_project_type')
    def _compute_x_is_overdue(self):
        now = fields.Datetime.now()
        for task in self:
            if (
                task.date_deadline
                and task.date_deadline < now
                and task.stage_id.name not in ('Done', 'Cancelled')
                and not (
                    task.project_id.x_project_type == 'internal' and task.stage_id.name == 'Done'
                )
                and not (
                    task.project_id.x_project_type == 'technical' and task.stage_id.name == 'Implemented'
                )
            ):
                task.x_is_overdue = True
            else:
                task.x_is_overdue = False

    def _notify_assigned_users(self, assigned_user_ids, assigned_by=None):
        if not assigned_user_ids:
            return
        current_uid = self.env.uid
        assigner = assigned_by or self.env.user
        Users = self.env['res.users'].sudo()

        for task in self:
            target_users = Users.browse(assigned_user_ids).filtered(lambda u: u.id != current_uid and u.active)
            if not target_users:
                continue

            project_name = task.project_id.name if task.project_id else (task.parent_id.project_id.name if task.parent_id else 'Technical Project')
            deadline_str = task.date_deadline.strftime('%b %d, %Y') if task.date_deadline else (task.end_date.strftime('%b %d, %Y') if hasattr(task, 'end_date') and task.end_date else 'Not set')
            phase_str = dict(task._fields['x_sdlc_phase'].selection).get(task.x_sdlc_phase, task.x_sdlc_phase) if hasattr(task, 'x_sdlc_phase') and task.x_sdlc_phase else (task.stage_id.name if task.stage_id else 'Planning')

            for user in target_users:
                partner = user.partner_id
                if not partner:
                    continue
                body = (
                    f"<div style='font-family: Arial, sans-serif; font-size: 13px; line-height: 1.5; color: #333;'>"
                    f"<p>Hello <b>{user.name}</b>,</p>"
                    f"<p>You have been assigned to task: <b><a href='/odoo/project.task/{task.id}'>{task.name}</a></b></p>"
                    f"<ul style='margin: 8px 0; padding-left: 20px;'>"
                    f"<li><b>Project:</b> {project_name}</li>"
                    f"<li><b>SDLC Phase:</b> {phase_str}</li>"
                    f"<li><b>Deadline:</b> {deadline_str}</li>"
                    f"<li><b>Assigned by:</b> {assigner.name}</li>"
                    f"</ul>"
                    f"</div>"
                )
                subject = f"Task Assignment: {task.name}"
                try:
                    task.message_notify(
                        partner_ids=[partner.id],
                        body=body,
                        subject=subject,
                    )
                except Exception as e:
                    _logger.warning("Failed to send assignment notification to %s: %s", user.name, e)

            try:
                task.message_post(
                    body=f"Assigned to {', '.join(target_users.mapped('name'))} by {assigner.name}",
                    message_type='notification',
                    subtype_xmlid='mail.mt_note',
                )
            except Exception:
                pass

    def write(self, vals):
        old_users = {}
        if 'user_ids' in vals:
            old_users = {t.id: t.user_ids.ids for t in self}

        if not self.env.context.get('skip_sdlc_sync'):
            if 'x_sdlc_phase' in vals and 'stage_id' not in vals:
                phase = vals['x_sdlc_phase']
                vals.setdefault('state', self._get_state_from_sdlc_phase(phase))
                if phase == 'implemented' and not vals.get('completed_date'):
                    vals['completed_date'] = fields.Date.context_today(self)

                res = super().write(vals)
                for task in self:
                    proj_id = task.project_id.id or (task.parent_id.project_id.id if task.parent_id else False)
                    stage = task._find_stage_for_sdlc_phase(phase, proj_id)
                    if stage and task.stage_id.id != stage.id:
                        task.with_context(skip_sdlc_sync=True).write({'stage_id': stage.id})
                    if 'user_ids' in vals:
                        new_assigned = [uid for uid in task.user_ids.ids if uid not in old_users.get(task.id, [])]
                        if new_assigned:
                            task._notify_assigned_users(new_assigned)

                projects = self.mapped('project_id')
                for project in projects:
                    project._sync_project_status()
                return res

            elif 'stage_id' in vals and 'x_sdlc_phase' not in vals:
                stage = self.env['project.task.type'].browse(vals['stage_id'])
                phase = self._get_sdlc_phase_from_stage(stage.name)
                vals['x_sdlc_phase'] = phase
                if phase == 'implemented':
                    vals.setdefault('state', '1_done')
                    if not vals.get('completed_date'):
                        vals['completed_date'] = fields.Date.context_today(self)
                elif phase == 'cancelled':
                    vals.setdefault('state', '1_canceled')
                elif phase == 'on_hold':
                    vals.setdefault('state', '04_waiting_normal')
                elif any(t.state in ('1_done', '1_canceled') for t in self):
                    vals.setdefault('state', '01_in_progress')

        res = super().write(vals)
        if 'user_ids' in vals:
            for task in self:
                new_assigned = [uid for uid in task.user_ids.ids if uid not in old_users.get(task.id, [])]
                if new_assigned:
                    task._notify_assigned_users(new_assigned)

        # Task stage/state changes refresh the parent project status for both
        # project types so the internal status chart reflects task progress.
        if 'stage_id' in vals or 'state' in vals or 'x_sdlc_phase' in vals:
            projects = self.mapped('project_id')
            for project in projects:
                project._sync_project_status()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('x_sdlc_phase') and not vals.get('stage_id'):
                proj_id = vals.get('project_id')
                if not proj_id and vals.get('parent_id'):
                    parent = self.browse(vals['parent_id'])
                    proj_id = parent.project_id.id if parent.project_id else False
                stage = self._find_stage_for_sdlc_phase(vals['x_sdlc_phase'], proj_id)
                if stage:
                    vals['stage_id'] = stage.id
                vals.setdefault('state', self._get_state_from_sdlc_phase(vals['x_sdlc_phase']))
                if vals['x_sdlc_phase'] == 'implemented' and not vals.get('completed_date'):
                    vals['completed_date'] = fields.Date.context_today(self)
            elif vals.get('stage_id') and not vals.get('x_sdlc_phase'):
                stage = self.env['project.task.type'].browse(vals['stage_id'])
                phase = self._get_sdlc_phase_from_stage(stage.name)
                vals['x_sdlc_phase'] = phase
                if phase == 'implemented':
                    vals.setdefault('state', '1_done')
                    if not vals.get('completed_date'):
                        vals['completed_date'] = fields.Date.context_today(self)
                elif phase == 'cancelled':
                    vals.setdefault('state', '1_canceled')
                elif phase == 'on_hold':
                    vals.setdefault('state', '04_waiting_normal')

        tasks = super().create(vals_list)
        # Notify newly assigned users on create
        for task in tasks:
            if task.user_ids:
                task._notify_assigned_users(task.user_ids.ids)

        # After tasks are created, promote project from New → In Progress if needed
        projects = tasks.mapped('project_id')
        for project in projects:
            project._sync_project_status()
        return tasks



    def action_convert_to_project(self):
        """Convert this task into a new Technical Project, moving any sub-tasks into it."""
        self.ensure_one()
        project_vals = {
            'name': self.name,
            'description': self.description or False,
            'partner_id': self.partner_id.id if self.partner_id else False,
            'user_id': self.user_ids[:1].id if self.user_ids else self.env.user.id,
            'company_id': self.company_id.id if self.company_id else self.env.company.id,
        }
        if 'x_project_type' in self.env['project.project']._fields:
            project_vals['x_project_type'] = 'technical'
        project = self.env['project.project'].create(project_vals)
        if self.child_ids:
            self.child_ids.write({
                'project_id': project.id,
                'parent_id': False,
            })
        self.message_post(
            body=_('Converted to Project: %s') % project.display_name
        )
        project.message_post(
            body=_('Created from Task: %s') % self.display_name
        )
        return {
            'type': 'ir.actions.act_window',
            'name': project.name,
            'res_model': 'project.project',
            'view_mode': 'form',
            'res_id': project.id,
            'target': 'current',
        }
