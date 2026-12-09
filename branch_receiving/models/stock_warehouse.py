# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class StockWarehouse(models.Model):
    _inherit = 'stock.warehouse'

    is_po_receiving_branch = fields.Boolean(
        "PO Receiving Branch", default=True,
        help="Unchecked warehouses are not proposed in the branch distribution "
             "of purchase orders. Use it to exclude old or duplicate warehouses.")
