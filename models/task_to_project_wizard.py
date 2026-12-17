# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class TaskToProjectWizard(models.TransientModel):
    _name = 'project.task.to.project.wizard'
    _description = 'Convert Task to Project Wizard'

    task_id = fields.Many2one('project.task', string='Source Task', required=True, readonly=True)
    project_name = fields.Char(string='New Project Name', required=True)
    project_type = fields.Selection(
        selection=[
            ('client', 'Client Project'),
            ('internal', 'Internal Project'),
            ('technical', 'Technical Project'),
        ],
        string='Project Type',
        required=True,
        default='technical',
    )
    user_id = fields.Many2one('res.users', string='Project Lead')
    archive_source_task = fields.Boolean(
        string='Archive Original Task',
        default=True,
        help='Recommended so the old task is not double-counted in dashboards.',
    )
    line_ids = fields.One2many(
        'project.task.to.project.wizard.line',
        'wizard_id',
        string='Subtask Mapping',
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        task_id = self.env.context.get('active_id')
        if task_id and self.env.context.get('active_model') == 'project.task':
            task = self.env['project.task'].browse(task_id)
            res.update({
                'task_id': task.id,
                'project_name': task.name,
                'project_type': task.project_id.x_project_type or 'technical',
                'user_id': task.user_ids[:1].id or task.project_id.user_id.id or self.env.user.id,
                'line_ids': [
                    (0, 0, {
                        'subtask_id': child.id,
                        'promote_to_main': True,
                    })
                    for child in task.child_ids.filtered('active')
                ],
            })
        return res

    def action_convert(self):
        self.ensure_one()
        source_task = self.task_id

        # Validate: any subtask left as a subtask needs a promoted Main Task as its parent
        promoted_lines = self.line_ids.filtered('promote_to_main')
        kept_sub_lines = self.line_ids.filtered(lambda l: not l.promote_to_main)

        if kept_sub_lines and not promoted_lines:
            raise UserError(_("At least one subtask must be promoted to a Main Task to hold the remaining subtasks."))

        default_parent = promoted_lines[:1].subtask_id if promoted_lines else False
        for line in kept_sub_lines:
            target = line.parent_subtask_id or default_parent
            if not target or target.id not in promoted_lines.mapped('subtask_id').ids:
                raise UserError(_(
                    "Subtask '%s' is set to stay a subtask—please select a promoted Main Task as its new parent.",
                    line.subtask_id.name,
                ))

        # 1. Create the new Project
        new_project = self.env['project.project'].create({
            'name': self.project_name,
            'x_project_type': self.project_type,
            'x_project_status': 'in_progress',
            'user_id': self.user_id.id or self.env.user.id,
            'partner_id': source_task.partner_id.id if source_task.partner_id else False,
            'description': source_task.description,
            'date_start': source_task.start_date or fields.Date.context_today(self),
            'date': source_task.date_deadline.date() if source_task.date_deadline else source_task.end_date,
        })

        # Helper to remap stage to the new project's stages
        def _remap_stage(task):
            if hasattr(task, 'x_sdlc_phase') and task.x_sdlc_phase:
                stage = task._find_stage_for_sdlc_phase(task.x_sdlc_phase, new_project.id)
                if stage:
                    return stage.id
            if task.stage_id:
                stage = self.env['project.task.type'].search([
                    ('project_ids', 'in', [new_project.id]),
                    ('name', '=ilike', task.stage_id.name),
                ], limit=1)
                if stage:
                    return stage.id
            first_stage = self.env['project.task.type'].search(
                [('project_ids', 'in', [new_project.id])], order='sequence asc', limit=1
            )
            return first_stage.id if first_stage else False

        def _get_all_descendants(root_task):
            desc = self.env['project.task']
            frontier = root_task.child_ids
            while frontier:
                desc |= frontier
                frontier = frontier.mapped('child_ids')
            return desc

        moved_tasks = self.env['project.task']

        # 2. Promote selected subtasks -> Main Tasks (and move their nested children as subtasks)
        for line in promoted_lines:
            sub = line.subtask_id
            stage_id = _remap_stage(sub)
            vals = {'project_id': new_project.id, 'parent_id': False}
            if stage_id:
                vals['stage_id'] = stage_id
            sub.with_context(skip_sdlc_sync=True).write(vals)
            moved_tasks |= sub

            # Keep nested sub-subtasks under their existing parent, just move project_id
            for nested in _get_all_descendants(sub):
                n_stage = _remap_stage(nested)
                n_vals = {'project_id': new_project.id}
                if n_stage:
                    n_vals['stage_id'] = n_stage
                nested.with_context(skip_sdlc_sync=True).write(n_vals)
                moved_tasks |= nested

        # 3. Keep unselected subtasks as Subtasks under their chosen Main Task
        for line in kept_sub_lines:
            sub = line.subtask_id
            new_parent = line.parent_subtask_id or default_parent
            stage_id = _remap_stage(sub)
            vals = {'project_id': new_project.id, 'parent_id': new_parent.id}
            if stage_id:
                vals['stage_id'] = stage_id
            sub.with_context(skip_sdlc_sync=True).write(vals)
            moved_tasks |= sub

            for nested in _get_all_descendants(sub):
                n_stage = _remap_stage(nested)
                n_vals = {'project_id': new_project.id}
                if n_stage:
                    n_vals['stage_id'] = n_stage
                nested.with_context(skip_sdlc_sync=True).write(n_vals)
                moved_tasks |= nested

        # 4. Re-link Timesheets, Risks & Client Actions to the new project
        all_affected = moved_tasks | source_task
        if 'account.analytic.line' in self.env:
            self.env['account.analytic.line'].sudo().search([
                ('task_id', 'in', moved_tasks.ids)
            ]).write({'project_id': new_project.id})

        self.env['project.risk.issue'].sudo().search([
            ('task_id', 'in', all_affected.ids)
        ]).write({'project_id': new_project.id})

        self.env['project.client.action'].sudo().search([
            ('task_id', 'in', all_affected.ids)
        ]).write({'project_id': new_project.id})

        # 5. Archive original task so it isn't double-counted
        if self.archive_source_task:
            source_task.write({'active': False})

        new_project._sync_project_status()

        # Open the newly created project
        return {
            'type': 'ir.actions.act_window',
            'name': new_project.name,
            'res_model': 'project.project',
            'res_id': new_project.id,
            'views': [[False, 'form']],
            'target': 'current',
        }


class TaskToProjectWizardLine(models.TransientModel):
    _name = 'project.task.to.project.wizard.line'
    _description = 'Subtask Promotion Line'

    wizard_id = fields.Many2one('project.task.to.project.wizard', required=True, ondelete='cascade')
    subtask_id = fields.Many2one('project.task', string='Subtask', required=True, readonly=True)
    promote_to_main = fields.Boolean(string='Promote to Main Task', default=True)
    parent_subtask_id = fields.Many2one(
        'project.task',
        string='Keep Under Main Task',
        domain="[('parent_id', '=', parent.task_id), ('id', '!=', subtask_id)]",
        help='If not promoted, choose which promoted Main Task this subtask should stay under.',
    )

