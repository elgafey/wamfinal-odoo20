# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = 'stock.move'

    @api.model_create_multi
    def create(self, vals_list):
        # On a branch receipt, only moves linked to a purchase order line are
        # allowed: they are created by the distribution itself, by a backorder
        # or by a return. Adding an arbitrary move would receive goods that
        # were never distributed.
        if not self.env.su:
            for vals in vals_list:
                picking = self.env['stock.picking'].browse(vals.get('picking_id'))
                if picking.is_branch_receipt and not vals.get('purchase_line_id'):
                    raise UserError(_(
                        "You cannot add products to the branch receipt %s. "
                        "Its quantities come from the distribution of the "
                        "purchase order.", picking.name))
        return super().create(vals_list)

    def write(self, vals):
        # The distributed quantities of a branch receipt cannot be increased:
        # adjust the distribution on the purchase order instead.
        if vals.get('product_uom_qty') is not None and not self.env.su:
            branch_moves = self.filtered(
                lambda move: move.picking_id.is_branch_receipt
                and move.state not in ('done', 'cancel'))
            for move in branch_moves:
                if move.uom_id.compare(vals['product_uom_qty'], move.product_uom_qty) > 0:
                    raise UserError(self.env._(
                        "You cannot increase the distributed quantity of %(product)s "
                        "on the branch receipt %(picking)s. Change the distribution "
                        "on the purchase order instead.",
                        product=move.product_id.display_name,
                        picking=move.picking_id.name,
                    ))
        return super().write(vals)
