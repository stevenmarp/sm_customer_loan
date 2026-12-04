from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    sm_customer_loan_id = fields.Many2one("sm.customer.loan", string="Customer / Vendor Loan", copy=False, ondelete="restrict", check_company=True, index=True)
