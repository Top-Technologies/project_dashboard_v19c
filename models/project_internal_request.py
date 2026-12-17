from odoo import models, fields, api


class ProjectInternalRequest(models.Model):
    _name = 'project.internal.request'
    _description = 'Internal Project Requirement / Request'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Requirement / Request', required=True)
    project_id = fields.Many2one(
        'project.project',
        string='Internal Project',
        required=True,
        ondelete='cascade',
        index=True,
        domain="[('x_project_type', '=', 'internal')]"
    )
    user_ids = fields.Many2many(
        'res.users',
        'project_internal_request_user_rel',
        'request_id',
        'user_id',
        string='Assignees'
    )
    date_start = fields.Date(string='Starting Date', default=fields.Date.context_today)
    date_deadline = fields.Date(string='Deadline')
    description = fields.Text(string='Description of Requirement')
    status = fields.Selection(
        selection=[
            ('new', 'New'),
            ('in_progress', 'In Progress'),
            ('done', 'Completed'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='new',
        required=True,
    )
    priority = fields.Selection(
        selection=[
            ('high', 'High'),
            ('medium', 'Medium'),
            ('low', 'Low'),
        ],
        string='Priority',
        default='medium',
        required=True,
    )
    category = fields.Selection(
        selection=[
            ('infrastructure', 'Infrastructure'),
            ('process', 'Process'),
            ('hr', 'HR'),
            ('it', 'IT'),
            ('finance', 'Finance'),
            ('other', 'Other'),
        ],
        string='Category',
        default='other',
    )
