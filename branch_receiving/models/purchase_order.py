# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
from markupsafe import Markup

from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_is_zero


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    qty_distributed = fields.Float(
        "Distributed Qty", compute='_compute_qty_distributed', compute_sudo=True,
        store=True, digits='Product Unit',
        help="Quantity of this line that has been distributed to the branch "
             "warehouses through branch receipts.")
    qty_undistributed = fields.Float(
        "Undistributed Qty", compute='_compute_qty_undistributed', compute_sudo=True,
        store=True, digits='Product Unit',
        help="Ordered quantity that has not been distributed to any branch yet.")

    @api.depends('move_ids.product_uom_qty', 'move_ids.uom_id', 'move_ids.state',
                 'move_ids.picking_id.is_branch_receipt', 'qty_received_method')
    def _compute_qty_distributed(self):
        for line in self:
            if line.qty_received_method != 'stock_moves':
                line.qty_distributed = 0.0
                continue
            distributed = 0.0
            for move in line.move_ids.filtered(
                    lambda m: m.picking_id.is_branch_receipt and m.state != 'cancel'):
                distributed += move.uom_id._compute_quantity(
                    move.product_uom_qty, line.uom_id, rounding_method='HALF-UP')
            line.qty_distributed = distributed

    @api.depends('product_qty', 'qty_distributed', 'qty_received_method')
    def _compute_qty_undistributed(self):
        for line in self:
            if line.qty_received_method != 'stock_moves':
                line.qty_undistributed = 0.0
                continue
            line.qty_undistributed = max(0.0, line.product_qty - line.qty_distributed)


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    distribution_state = fields.Selection(
        selection=[
            ('none', "Not Distributed"),
            ('partial', "Partially Distributed"),
            ('full', "Fully Distributed"),
        ],
        string="Branch Distribution", compute='_compute_distribution_state',
        compute_sudo=True, store=True, copy=False,
        help="Distribution of the product quantities of this order across the "
             "branch warehouses.")
    branch_picking_count = fields.Integer(
        "Branch Receipts Count", compute='_compute_branch_picking_count')

    # ------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------

    def _get_distributable_lines(self):
        """Lines that can be distributed: real product lines received through stock moves."""
        return self.order_line.filtered(
            lambda line: not line.display_type and line.qty_received_method == 'stock_moves')

    @api.depends('state', 'order_line.qty_distributed', 'order_line.product_qty',
                 'order_line.qty_received_method', 'order_line.display_type')
    def _compute_distribution_state(self):
        precision = self.env['decimal.precision'].precision_get('Product Unit')
        for order in self:
            lines = order.order_line.filtered(
                lambda line: not line.display_type and line.qty_received_method == 'stock_moves')
            ordered = sum(lines.mapped('product_qty'))
            distributed = sum(lines.mapped('qty_distributed'))
            if float_is_zero(distributed, precision_digits=precision):
                order.distribution_state = 'none'
            elif float_compare(distributed, ordered, precision_digits=precision) >= 0:
                order.distribution_state = 'full'
            else:
                order.distribution_state = 'partial'

    @api.depends('picking_ids', 'picking_ids.is_branch_receipt')
    def _compute_branch_picking_count(self):
        for order in self:
            order.branch_picking_count = len(order.picking_ids.filtered('is_branch_receipt'))

    # ------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------

    def action_open_distribution_wizard(self):
        self.ensure_one()
        self._check_can_distribute()
        return {
            'name': _("Distribute to Branches"),
            'type': 'ir.actions.act_window',
            'res_model': 'distribute.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_purchase_order_id': self.id,
            },
        }

    def action_cancel_distribution(self):
        self.ensure_one()
        if self.state != 'purchase':
            raise UserError(_("You can only cancel the distribution of confirmed purchase orders."))
        branch_pickings = self.picking_ids.filtered('is_branch_receipt')
        processed = branch_pickings.filtered(lambda picking: picking.state == 'done')
        if processed:
            raise UserError(self.env._(
                "The distribution of %(order)s cannot be cancelled: the receipt(s) "
                "%(pickings)s already received goods (partly or fully). Return the "
                "goods first using the Return button on the receipt.",
                order=self.name,
                pickings=', '.join(processed.mapped('name')),
            ))
        to_cancel = branch_pickings.filtered(lambda picking: picking.state != 'cancel')
        to_cancel.sudo().action_cancel()
        # Restore the standard receipt with the quantities that are back to "undistributed".
        self.sudo()._create_picking()
        self.message_post(body=self.env._(
            "The distribution to the branches has been cancelled by %s. "
            "The cancelled quantities are back to \"undistributed\".",
            self.env.user.name,
        ))
        return True

    def action_view_branch_picking(self):
        self.ensure_one()
        pickings = self.picking_ids.filtered('is_branch_receipt')
        if len(pickings) == 1:
            return {
                'name': _("Branch Receipt"),
                'type': 'ir.actions.act_window',
                'res_model': 'stock.picking',
                'view_mode': 'form',
                'res_id': pickings.id,
            }
        return {
            'name': _("Branch Receipts"),
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'list,kanban,form',
            'domain': [('id', 'in', pickings.ids)],
            'context': {'contact_display': 'partner_address'},
        }

    # ------------------------------------------------------------
    # Distribution
    # ------------------------------------------------------------

    def _check_can_distribute(self):
        self.ensure_one()
        if self.state != 'purchase':
            raise UserError(_("You can only distribute confirmed purchase orders."))
        if not self._get_distributable_lines():
            raise UserError(_(
                "This purchase order has no product line that can be distributed "
                "to the branches."))
        other_receipts = self.order_line.move_ids.filtered(
            lambda move: move.state == 'done'
            and (not move.picking_id or not move.picking_id.is_branch_receipt))
        if other_receipts:
            raise UserError(self.env._(
                "Some quantities of %(order)s were already received on a receipt that "
                "is not a branch receipt (%(pickings)s). Cancel that receipt or handle "
                "it before distributing the order to the branches.",
                order=self.name,
                pickings=', '.join(other_receipts.mapped('picking_id.name')),
            ))

    def _check_distribution_quantities(self, distribution):
        """Distribution is a dict {warehouse: [(line, qty in the line's UoM)]}."""
        self.ensure_one()
        precision = self.env['decimal.precision'].precision_get('Product Unit')
        quantities_by_line = {}
        for line_quantities in distribution.values():
            for line, quantity in line_quantities:
                quantities_by_line[line] = quantities_by_line.get(line, 0.0) + quantity
        if not quantities_by_line:
            raise UserError(_("Enter at least one quantity to distribute."))
        for line, quantity in quantities_by_line.items():
            if quantity < 0:
                raise UserError(_("Distributed quantities cannot be negative."))
            if float_compare(quantity, line.qty_undistributed, precision_digits=precision) > 0:
                raise UserError(self.env._(
                    "The total quantity distributed of %(product)s (%(distributed)s %(uom)s) "
                    "exceeds the remaining undistributed quantity (%(remaining)s %(uom)s).",
                    product=line.product_id.display_name,
                    distributed=quantity,
                    remaining=line.qty_undistributed,
                    uom=line.uom_id.name,
                ))

    def _confirm_distribution(self, distribution):
        """Create one branch receipt per warehouse, cancel the standard receipt
        created at the confirmation of the order and notify the branch employees.

        :param distribution: dict {stock.warehouse: list[(purchase.order.line, quantity)]}
            quantities are expressed in the UoM of the purchase order line.
        """
        self.ensure_one()
        self._check_can_distribute()
        self._check_distribution_quantities(distribution)
        self._cancel_standard_receipt()
        picking_by_warehouse = self._create_branch_receipts(distribution)
        self.message_post(body=self.env._(
            "The order has been distributed to the branches: %s",
            Markup('<br/>').join(
                self.env._("%(warehouse)s: %(receipt)s",
                           warehouse=warehouse.display_name,
                           receipt=picking._get_html_link())
                for warehouse, picking in picking_by_warehouse.items()
            ),
        ))
        return self.env['stock.picking'].concat(*picking_by_warehouse.values())

    def _cancel_standard_receipt(self):
        """Cancel the receipt moves that are not branch receipts (the standard
        receipt created when the order was confirmed) so that the same quantity
        cannot be received twice."""
        self.ensure_one()
        moves = self.order_line.move_ids.filtered(
            lambda move: move.state not in ('done', 'cancel')
            and (not move.picking_id or not move.picking_id.is_branch_receipt))
        moves.sudo()._action_cancel()

    def _create_branch_receipts(self, distribution):
        """Create, confirm and reserve one receipt per branch warehouse.

        :return: dict {stock.warehouse: stock.picking}
        """
        self.ensure_one()
        order = self.sudo()
        picking_by_warehouse = {}
        for warehouse, line_quantities in distribution.items():
            picking = order.env['stock.picking'].create(
                order._prepare_branch_picking_vals(warehouse, line_quantities))
            order.env['stock.move'].create([
                order._prepare_branch_move_vals(line, warehouse, picking, quantity)
                for line, quantity in line_quantities
            ])
            picking.with_context(skip_zero_demand_check=True).action_confirm()
            picking.action_assign()
            order._notify_branch_users(picking)
            picking_by_warehouse[warehouse] = picking
        return picking_by_warehouse

    def _prepare_branch_picking_vals(self, warehouse, line_quantities):
        self.ensure_one()
        supplier_location = (
            self.partner_id.sudo().property_stock_supplier
            or self.env.ref('stock.stock_location_suppliers'))
        dates = [
            line.date_planned or self.date_planned
            for line, quantity in line_quantities
            if line.date_planned or self.date_planned
        ]
        return {
            'picking_type_id': warehouse.in_type_id.id,
            'location_id': supplier_location.id,
            'location_dest_id': warehouse.lot_stock_id.id,
            'partner_id': self.partner_id.id,
            'origin': self.name,
            'company_id': warehouse.company_id.id,
            'scheduled_date': min(dates) if dates else fields.Datetime.now(),
            'is_branch_receipt': True,
        }

    def _prepare_branch_move_vals(self, line, warehouse, picking, quantity):
        """Branch receipt move values, mirroring
        ``purchase.order.line._prepare_stock_move_vals`` so that ``qty_received``,
        three-way matching and the receipt status keep working."""
        self.ensure_one()
        if not self.reference_ids:
            self.reference_ids = self.reference_ids.create(self._prepare_reference_vals())
        quantity_product_uom, product_uom = line.uom_id._adjust_uom_quantities(
            quantity, line.product_id.uom_id)
        date_planned = line.date_planned or self.date_planned
        return {
            'product_id': line.product_id.id,
            'date': date_planned,
            'date_deadline': date_planned,
            'location_id': picking.location_id.id,
            'location_dest_id': warehouse.lot_stock_id.id,
            'forecasted_location_id': warehouse.lot_stock_id.id,
            'picking_id': picking.id,
            'partner_id': self.dest_address_id.id or self.partner_id.id,
            'state': 'draft',
            'purchase_line_id': line.id,
            'company_id': self.company_id.id,
            'price_unit': line._get_stock_move_price_unit(),
            'picking_type_id': warehouse.in_type_id.id,
            'priority': self.priority,
            'reference_ids': [Command.set(self.reference_ids.ids)],
            'origin': self.name,
            'propagate_cancel': line.propagate_cancel,
            'warehouse_id': warehouse.id,
            'product_uom_qty': quantity_product_uom,
            'uom_id': product_uom.id,
            'sequence': line.sequence,
        }

    def _notify_branch_users(self, picking):
        """Schedule an activity on the receipt for every employee of the branch."""
        self.ensure_one()
        warehouse = picking.picking_type_id.warehouse_id
        users = self.env['res.users'].sudo().search([
            ('branch_warehouse_ids', 'in', warehouse.ids),
            ('share', '=', False),
        ])
        if not users:
            return
        note = self.env._(
            "<p>A new receipt %s for the purchase order %s is waiting to be received "
            "in your branch %s.</p>",
            picking._get_html_link(), self._get_html_link(), warehouse.display_name,
        )
        for user in users:
            picking.activity_schedule(
                'mail.mail_activity_data_todo',
                date_deadline=fields.Date.context_today(self),
                summary=_("New branch receipt to validate"),
                note=note,
                user_id=user.id,
            )
