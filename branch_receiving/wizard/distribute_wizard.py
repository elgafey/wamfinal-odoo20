# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
import json

from lxml import etree

from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

MAX_BRANCH_SLOTS = 20
_SLOT_FIELD_NAMES = [f'qty_{index}' for index in range(1, MAX_BRANCH_SLOTS + 1)]


class DistributeWizard(models.TransientModel):
    _name = 'distribute.wizard'
    _description = "Branch Distribution"

    purchase_order_id = fields.Many2one(
        'purchase.order', string="Purchase Order", required=True, readonly=True,
        ondelete='cascade')
    company_id = fields.Many2one(
        related='purchase_order_id.company_id')
    branch_ids = fields.Many2many(
        'stock.warehouse', string="Branches",
        domain="[('is_po_receiving_branch', '=', True)]",
        help="Branches that will receive the quantities (step 1).")
    line_ids = fields.One2many(
        'distribute.wizard.line', 'wizard_id', string="Lines", copy=True)
    # Ordered ids of the branches applied to the quantity grid, so that the
    # slots keep their meaning when the user comes back to step 1 and returns.
    applied_branch_ids_json = fields.Char(readonly=True)

    # ------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------

    def action_next(self):
        """Step 1 -> step 2: validate the selection and open the quantity grid."""
        self.ensure_one()
        branches = self.branch_ids.filtered(
            lambda warehouse: warehouse.is_po_receiving_branch
            and warehouse.company_id == self.company_id)
        if not branches:
            raise UserError(_("Select at least one branch before continuing."))
        ordered = branches.sorted(key=lambda warehouse: (warehouse.sequence, warehouse.display_name, warehouse.id))
        if len(ordered) > MAX_BRANCH_SLOTS:
            raise UserError(self.env._(
                "You selected %(count)s branches but the quantity grid supports at "
                "most %(max)s branches. Deselect some branches to continue.",
                count=len(ordered), max=MAX_BRANCH_SLOTS,
            ))
        branch_ids = ordered.ids
        if self._applied_branch_ids() != branch_ids:
            # The selection changed: the slots no longer match the same
            # branches, so the previously entered quantities are dropped.
            self.line_ids.write({name: 0.0 for name in _SLOT_FIELD_NAMES})
        self.applied_branch_ids_json = json.dumps(branch_ids)
        # Remember the selection as the user's default for the next time.
        self.env['ir.default'].sudo().set(
            'distribute.wizard', 'branch_ids', branch_ids, user_id=True, company_id=False)
        return {
            'name': _("Distribute to Branches"),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('branch_receiving.distribute_wizard_view_form_step2').id, 'form')],
            'target': 'new',
            'context': {
                'default_purchase_order_id': self.purchase_order_id.id,
                'dist_branch_ids': branch_ids,
                # The web client only forwards "lang" and "*_view_ref" context
                # keys when it loads views (web/static/src/views/
                # view_service.js): the branch selection must travel in a
                # "*_view_ref" key to reach get_view and to make both the
                # server view cache and the browser response cache depend on
                # the selection.
                'dist_grid_view_ref': ','.join(str(branch_id) for branch_id in branch_ids),
            },
        }

    def action_back_to_branches(self):
        """Step 2 -> step 1. The entered quantities are kept on the wizard:
        they survive as long as the branch selection stays the same."""
        self.ensure_one()
        return {
            'name': _("Distribute to Branches"),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('branch_receiving.distribute_wizard_view_form_step1').id, 'form')],
            'target': 'new',
            'context': {'default_purchase_order_id': self.purchase_order_id.id},
        }

    def _applied_branch_ids(self):
        """Ordered ids of the branches mapped to the slots qty_1 ... qty_n."""
        if self.env.context.get('dist_branch_ids'):
            return [int(branch_id) for branch_id in self.env.context['dist_branch_ids']]
        if self.applied_branch_ids_json:
            return json.loads(self.applied_branch_ids_json)
        return []

    def _get_applied_branches(self):
        branch_ids = self._applied_branch_ids()
        return self.env['stock.warehouse'].browse(branch_ids).exists()

    # ------------------------------------------------------------
    # Grid helpers (step 2 header buttons)
    # ------------------------------------------------------------

    def action_distribute_equally(self):
        """Fill the slots with the remaining quantity split equally across the
        selected branches, per product. The user can still edit the grid."""
        self.ensure_one()
        warehouses = self._get_applied_branches()
        if not warehouses:
            raise UserError(_("Select at least one branch before continuing."))
        count = len(warehouses)
        for line in self.line_ids:
            quantity = line.remaining_qty / count
            vals = {
                name: (quantity if index < count else 0.0)
                for index, name in enumerate(_SLOT_FIELD_NAMES)
            }
            line.write(vals)
        return True

    def action_clear_slots(self):
        """Empty every quantity slot. The user can still edit the grid."""
        self.ensure_one()
        self.line_ids.write({name: 0.0 for name in _SLOT_FIELD_NAMES})
        return True

    # ------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------

    def action_distribute(self):
        """Convert the slots into the (line x branch x qty) structure and run
        the existing distribution logic."""
        self.ensure_one()
        warehouses = self._get_applied_branches()
        distribution = {}
        for line in self.line_ids:
            for index, warehouse in enumerate(warehouses):
                quantity = line[_SLOT_FIELD_NAMES[index]]
                if quantity:
                    if quantity < 0:
                        raise UserError(_("Distributed quantities cannot be negative."))
                    distribution.setdefault(warehouse, []).append(
                        (line.purchase_line_id, quantity))
        # _confirm_distribution validates the per-line totals (naming the
        # products and the excess) and refuses an empty distribution.
        self.purchase_order_id._confirm_distribution(distribution)
        return self.purchase_order_id.action_view_branch_picking()

    # ------------------------------------------------------------
    # Defaults / dynamic view
    # ------------------------------------------------------------

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        order = self.env['purchase.order'].browse(
            res.get('purchase_order_id')
            or self.env.context.get('default_purchase_order_id')
            or (self.env.context.get('active_id')
                if self.env.context.get('active_model') == 'purchase.order' else None))
        if order:
            precision = self.env['decimal.precision'].precision_get('Product Unit')
            res['line_ids'] = [
                Command.create({'purchase_line_id': line.id})
                for line in order._get_distributable_lines()
                if float_compare(line.qty_undistributed, 0.0, precision_digits=precision) > 0
            ]
            if 'branch_ids' in res:
                # The remembered selection may contain stale, archived or
                # cross-company warehouses: keep only the valid ones.
                selected_ids = self._extract_ids(res['branch_ids'])
                valid = self.env['stock.warehouse'].search([
                    ('id', 'in', selected_ids),
                    ('is_po_receiving_branch', '=', True),
                    ('company_id', '=', order.company_id.id),
                ])
                res['branch_ids'] = [(Command.set(valid.ids))]
        return res

    @staticmethod
    def _extract_ids(commands):
        """Ids out of an x2many default value (list of commands or plain ids)."""
        ids = []
        for command in commands or []:
            if isinstance(command, (list, tuple)) and command:
                if command[0] in (Command.SET, Command.UPDATE, Command.CREATE):
                    inner = command[2] if len(command) > 2 else []
                    ids.extend(inner.ids if hasattr(inner, 'ids') else (inner or []))
                elif command[0] in (Command.LINK, Command.DELETE):
                    ids.append(command[1])
            elif isinstance(command, int):
                ids.append(command)
        return [id_ for id_ in ids if id_]

    def _get_grid_branch_ids(self):
        """Ordered branch ids of the step 2 grid, as available in the current
        context.

        The web client strips every context key except ``lang`` and keys
        ending with ``_view_ref`` when it loads views (see
        ``web/static/src/views/view_service.js``), so ``action_next`` passes
        the selection twice: ``dist_grid_view_ref`` (a ``*_view_ref`` key,
        which survives the view-loading filter and makes the server view
        cache and the browser response cache depend on the selection) and
        ``dist_branch_ids`` (still forwarded on record-level RPCs such as the
        Confirm button).
        """
        ref = self.env.context.get('dist_grid_view_ref')
        if ref:
            try:
                return [int(part) for part in str(ref).split(',') if part.strip()]
            except ValueError:
                return []
        branch_ids = self.env.context.get('dist_branch_ids') or []
        return [int(branch_id) for branch_id in branch_ids]

    def _get_view(self, view_id=None, view_type='form', **options):
        """Inject one quantity column per selected branch in the inline
        ``<list>`` of the step 2 form (the columns live in the wizard form
        arch, so the injection must be done on the wizard model).

        The injection is done here rather than in ``get_view`` so that the
        post-processing of ``_get_view_cache`` collects the injected
        ``qty_*`` fields in the ``models`` metadata returned to the web
        client; the whole result is then cached by ``_get_view_cache`` under
        the key built by ``_get_view_cache_key``, which includes the selected
        branches.
        """
        arch, view = super()._get_view(view_id=view_id, view_type=view_type, **options)
        if view_type == 'form':
            branch_ids = self._get_grid_branch_ids()
            if branch_ids:
                arch = self._inject_branch_columns(arch, branch_ids)
        return arch, view

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        """The step 2 grid depends on the selected branches: they must be
        part of the view cache key (the default key covers the view id, the
        view type, the lang and the ``*_view_ref`` context keys only)."""
        key = super()._get_view_cache_key(view_id=view_id, view_type=view_type, **options)
        branch_ids = self._get_grid_branch_ids()
        if branch_ids:
            key += ('dist_branch_ids', tuple(branch_ids))
        return key

    def _inject_branch_columns(self, arch, branch_ids):
        if isinstance(arch, str):
            arch = etree.fromstring(arch)
        lists = arch.xpath(".//field[@name='line_ids']/list")
        if not lists:
            return arch
        list_element = lists[0]
        for element in list_element.xpath("./field[starts-with(@name, 'qty_')]"):
            list_element.remove(element)
        anchor = list_element.xpath("./field[@name='total_entered']")
        anchor = anchor[0] if anchor else None
        warehouses = self.env['stock.warehouse'].browse(branch_ids).exists()
        for index, warehouse in enumerate(warehouses):
            element = etree.Element('field')
            element.set('name', f'qty_{index + 1}')
            element.set('string', warehouse.display_name)
            # ~64px of content + the cell paddings -> a column of about 80px,
            # so 10 branch columns take about 800px (see the sizing target).
            element.set('width', '64px')
            if anchor is not None:
                anchor.addprevious(element)
            else:
                list_element.append(element)
        return arch


class DistributeWizardLine(models.TransientModel):
    _name = 'distribute.wizard.line'
    _description = "Branch Distribution Line"
    _order = 'id'

    wizard_id = fields.Many2one(
        'distribute.wizard', string="Wizard", required=True, ondelete='cascade')
    purchase_line_id = fields.Many2one(
        'purchase.order.line', string="Purchase Order Line", required=True, readonly=True,
        ondelete='cascade')
    product_id = fields.Many2one(
        related='purchase_line_id.product_id')
    uom_id = fields.Many2one(
        related='purchase_line_id.uom_id')
    ordered_qty = fields.Float(
        related='purchase_line_id.product_qty', string="Ordered", digits='Product Unit')
    distributed_qty = fields.Float(
        related='purchase_line_id.qty_distributed', string="Already Distributed",
        digits='Product Unit')
    remaining_qty = fields.Float(
        related='purchase_line_id.qty_undistributed', string="Remaining", digits='Product Unit')
    total_entered = fields.Float(
        compute='_compute_totals', string="Total Entered", digits='Product Unit',
        help="Sum of the quantities entered across the branch columns.")
    left_after = fields.Float(
        compute='_compute_totals', string="Left After", digits='Product Unit',
        help="Remaining quantity minus the total entered: negative means the "
             "line is over-distributed, zero means fully distributed.")
    qty_1 = fields.Float("Branch Slot 1", digits='Product Unit', default=0.0)
    qty_2 = fields.Float("Branch Slot 2", digits='Product Unit', default=0.0)
    qty_3 = fields.Float("Branch Slot 3", digits='Product Unit', default=0.0)
    qty_4 = fields.Float("Branch Slot 4", digits='Product Unit', default=0.0)
    qty_5 = fields.Float("Branch Slot 5", digits='Product Unit', default=0.0)
    qty_6 = fields.Float("Branch Slot 6", digits='Product Unit', default=0.0)
    qty_7 = fields.Float("Branch Slot 7", digits='Product Unit', default=0.0)
    qty_8 = fields.Float("Branch Slot 8", digits='Product Unit', default=0.0)
    qty_9 = fields.Float("Branch Slot 9", digits='Product Unit', default=0.0)
    qty_10 = fields.Float("Branch Slot 10", digits='Product Unit', default=0.0)
    qty_11 = fields.Float("Branch Slot 11", digits='Product Unit', default=0.0)
    qty_12 = fields.Float("Branch Slot 12", digits='Product Unit', default=0.0)
    qty_13 = fields.Float("Branch Slot 13", digits='Product Unit', default=0.0)
    qty_14 = fields.Float("Branch Slot 14", digits='Product Unit', default=0.0)
    qty_15 = fields.Float("Branch Slot 15", digits='Product Unit', default=0.0)
    qty_16 = fields.Float("Branch Slot 16", digits='Product Unit', default=0.0)
    qty_17 = fields.Float("Branch Slot 17", digits='Product Unit', default=0.0)
    qty_18 = fields.Float("Branch Slot 18", digits='Product Unit', default=0.0)
    qty_19 = fields.Float("Branch Slot 19", digits='Product Unit', default=0.0)
    qty_20 = fields.Float("Branch Slot 20", digits='Product Unit', default=0.0)

    @api.depends('remaining_qty', *_SLOT_FIELD_NAMES)
    def _compute_totals(self):
        for line in self:
            total = sum(line[name] for name in _SLOT_FIELD_NAMES)
            line.total_entered = total
            line.left_after = line.remaining_qty - total
