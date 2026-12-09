# -*- coding: utf-8 -*-
# Part of branch_receiving. See LICENSE file for full copyright and licensing details.
{
    'name': 'Branch Receiving',
    'version': '20.0.2.2.0',
    'category': 'Supply Chain/Inventory',
    'summary': 'Suppliers deliver directly to the branches: distribute PO '
               'quantities per branch and receive at each branch',
    'description': """
Branch Receiving
================
There is no central warehouse. Suppliers deliver directly to the branches.
The purchasing officer distributes the quantity of each purchase order line
across the branch warehouses; the system generates one receipt (stock.picking)
per branch, linked to the original purchase order. Branch employees see only
their own branch's receipts, receive the goods and validate them.
""",
    'author': 'Islam Elgafey',
    'license': 'LGPL-3',
    'depends': ['purchase', 'purchase_stock', 'stock'],
    'data': [
        'security/groups.xml',
        'security/ir.access.csv',
        'security/rules.xml',
        'views/res_users_views.xml',
        'views/stock_warehouse_views.xml',
        'views/purchase_order_views.xml',
        'wizard/distribute_wizard_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'branch_receiving/static/src/distribute_wizard.scss',
        ],
    },
    'installable': True,
    'application': True,
}
