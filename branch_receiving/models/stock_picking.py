# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    is_branch_receipt = fields.Boolean(
        "Branch Receipt", copy=True,
        help="Created by the distribution of a purchase order to the branch "
             "warehouses. Branch receiving employees only see the branch "
             "receipts of their own branches.")

    def button_validate(self):
        self._branch_receiving_check_validate_rights()
        self._branch_receiving_check_over_receipt()
        return super().button_validate()

    def _branch_receiving_check_validate_rights(self):
        """The distribution officer sees all receipts but validating them is
        the job of the branch employees."""
        user = self.env.user
        if user.has_group('branch_receiving.group_branch_distribution_officer') \
                and not user.has_group('branch_receiving.group_branch_receiving_employee'):
            branch_receipts = self.filtered('is_branch_receipt')
            if branch_receipts:
                raise UserError(self.env._(
                    "As a Purchase Distribution Officer you cannot validate the "
                    "branch receipt(s) %(pickings)s. Receiving the goods is done "
                    "by the branch employees.",
                    pickings=', '.join(branch_receipts.mapped('name')),
                ))

    def _branch_receiving_check_over_receipt(self):
        """A branch can never receive more than the quantity that was
        distributed to it."""
        for picking in self.filtered('is_branch_receipt'):
            for move in picking.move_ids.filtered(
                    lambda move: move.state not in ('done', 'cancel')):
                if move.uom_id.compare(move.quantity, move.product_uom_qty) > 0:
                    raise UserError(self.env._(
                        "You cannot receive more than the quantity distributed to "
                        "this branch on receipt %(picking)s: %(quantity)s %(uom)s of "
                        "%(product)s were entered while only %(demand)s %(uom)s are "
                        "distributed.",
                        picking=picking.name,
                        product=move.product_id.display_name,
                        quantity=move.uom_id.round(move.quantity),
                        demand=move.uom_id.round(move.product_uom_qty),
                        uom=move.uom_id.name,
                    ))
