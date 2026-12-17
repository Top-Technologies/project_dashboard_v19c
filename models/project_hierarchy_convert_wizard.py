# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ProjectHierarchyConvertWizard(models.TransientModel):
    _name = 'project.hierarchy.convert.wizard'
    _description = 'Convert Project / Parent Task / Subtask'

    source_type = fields.Selection(
        selection=[
            ('task', 'Task / Subtask'),
            ('project', 'Project'),
        ],
        string='Source Type',
        default='task',
        required=True,
    )
    source_task_id = fields.Many2one(
        'project.task',
        string='Source Task',
    )
    source_project_id = fields.Many2one(
        'project.project',
        string='Source Project',
    )
    target_level = fields.Selection(
        selection=[
            ('project', 'Project'),
            ('parent_task', 'Parent Task (Main Task)'),
            ('subtask', 'Subtask'),
        ],
        string='Change To',
        default='project',
        required=True,
    )
    target_project_type = fields.Selection(
        selection=[
            ('client', 'Client Project'),
            ('internal', 'Internal Project'),
            ('technical', 'Technical Project'),
        ],
        string='Project Type',
        default='technical',
    )
    target_project_id = fields.Many2one(
        'project.project',
        string='Target Project',
    )
    target_parent_task_id = fields.Many2one(
        'project.task',
        string='Target Parent Task',
        domain="[('parent_id', '=', False)]",
    )
    archive_source = fields.Boolean(
        string='Archive Original Record',
        default=True,
        help='Archive the original task or project after creating the new record.',
    )

    def action_convert(self):
        self.ensure_one()
        if self.source_type == 'task':
            return self._convert_from_task()
        return self._convert_from_project()

    def _convert_from_task(self):
        task = self.source_task_id
        if not task:
            raise UserError(_('Please select a Source Task.'))

        if self.target_level == 'project':
            vals = {
                'name': task.name,
                'x_project_type': self.target_project_type or 'technical',
                'x_project_status': 'new',
                'user_id': task.user_ids[:1].id if task.user_ids else False,
            }
            if task.date_deadline:
                vals['date'] = task.date_deadline.date() if hasattr(task.date_deadline, 'date') else task.date_deadline
            new_project = self.env['project.project'].create(vals)

            # Promote subtasks of this task to main tasks under the new project
            if task.child_ids:
                task.child_ids.write({
                    'parent_id': False,
                    'project_id': new_project.id,
                })

            if self.archive_source:
                task.active = False

            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.project',
                'res_id': new_project.id,
                'view_mode': 'form',
                'target': 'current',
            }

        if self.target_level == 'parent_task':
            vals = {'parent_id': False}
            if self.target_project_id:
                vals['project_id'] = self.target_project_id.id
            task.write(vals)
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.task',
                'res_id': task.id,
                'view_mode': 'form',
                'target': 'current',
            }

        if self.target_level == 'subtask':
            if not self.target_parent_task_id:
                raise UserError(_('Please select a Target Parent Task.'))
            if self.target_parent_task_id.id == task.id:
                raise UserError(_('A task cannot be a subtask of itself.'))
            task.write({
                'parent_id': self.target_parent_task_id.id,
                'project_id': self.target_parent_task_id.project_id.id,
            })
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.task',
                'res_id': task.id,
                'view_mode': 'form',
                'target': 'current',
            }

    def _convert_from_project(self):
        project = self.source_project_id
        if not project:
            raise UserError(_('Please select a Source Project.'))

        if self.target_level == 'project':
            if self.target_project_type:
                project.x_project_type = self.target_project_type
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.project',
                'res_id': project.id,
                'view_mode': 'form',
                'target': 'current',
            }

        if self.target_level == 'parent_task':
            if not self.target_project_id:
                raise UserError(_('Please select a Target Project.'))
            new_task = self.env['project.task'].create({
                'name': project.name,
                'project_id': self.target_project_id.id,
                'user_ids': [(6, 0, [project.user_id.id])] if project.user_id else False,
            })
            top_tasks = self.env['project.task'].search([
                ('project_id', '=', project.id),
                ('parent_id', '=', False),
            ])
            if top_tasks:
                top_tasks.write({
                    'parent_id': new_task.id,
                    'project_id': self.target_project_id.id,
                })
            if self.archive_source:
                project.active = False
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.task',
                'res_id': new_task.id,
                'view_mode': 'form',
                'target': 'current',
            }

        if self.target_level == 'subtask':
            if not self.target_parent_task_id:
                raise UserError(_('Please select a Target Parent Task.'))
            new_task = self.env['project.task'].create({
                'name': project.name,
                'parent_id': self.target_parent_task_id.id,
                'project_id': self.target_parent_task_id.project_id.id,
                'user_ids': [(6, 0, [project.user_id.id])] if project.user_id else False,
            })
            if self.archive_source:
                project.active = False
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'project.task',
                'res_id': new_task.id,
                'view_mode': 'form',
                'target': 'current',
            }
