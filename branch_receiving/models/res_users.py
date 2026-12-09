# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    branch_warehouse_ids = fields.Many2many(
        'stock.warehouse', 'branch_receiving_user_warehouse_rel', 'user_id', 'warehouse_id',
        string='Branch Warehouses',
        domain="[('company_id', 'in', company_ids)]",
        help="Warehouses (branches) this user is responsible for. The branch "
             "receiving employees only see the receipts of these warehouses.")

    def _get_invalidation_fields(self):
        # Changing the branches of a user must refresh the access domains,
        # which embed the user's own branch warehouses.
        return super()._get_invalidation_fields() | {'branch_warehouse_ids'}
