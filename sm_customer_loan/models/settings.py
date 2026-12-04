from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    sm_loan_advanced_intervals = fields.Boolean(string="Advanced Installment Intervals", config_parameter="sm_customer_loan.advanced_intervals", help="Choose the number of months, years or days between loan installments.")
