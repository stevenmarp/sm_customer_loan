from odoo import api, fields, models, _
from odoo.exceptions import UserError


class LoanPayment(models.TransientModel):
    _name = "sm.customer.loan.payment"
    _description = "Loan Repayment"
    _check_company_auto = True

    loan_id = fields.Many2one("sm.customer.loan", required=True, readonly=True, check_company=True)
    installment_id = fields.Many2one("sm.customer.loan.installment", readonly=True)
    company_id = fields.Many2one(related="loan_id.company_id")
    currency_id = fields.Many2one(related="loan_id.currency_id")
    mode = fields.Selection([("installment", "Installment"), ("payoff", "Full Loan")], required=True, default="installment", readonly=True)
    journal_id = fields.Many2one("account.journal", string="Journal", required=True, compute="_compute_journal", store=True, precompute=True, readonly=False, check_company=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    principal_amount = fields.Monetary(string="Principal Amount", compute="_compute_principal")
    interest_amount = fields.Monetary(string="Interest Amount", compute="_compute_interest", store=True, readonly=False)
    total_amount = fields.Monetary(compute="_compute_total")

    @api.depends("loan_id")
    def _compute_journal(self):
        for wizard in self:
            wizard.journal_id = wizard.loan_id.journal_id

    @api.depends("loan_id.remaining_principal", "installment_id", "mode")
    def _compute_principal(self):
        for wizard in self:
            wizard.principal_amount = wizard.installment_id.principal_amount if wizard.mode == "installment" else wizard.loan_id.remaining_principal

    @api.depends("installment_id", "mode")
    def _compute_interest(self):
        for wizard in self:
            wizard.interest_amount = wizard.installment_id.interest_amount if wizard.mode == "installment" else 0

    @api.depends("principal_amount", "interest_amount")
    def _compute_total(self):
        for wizard in self:
            wizard.total_amount = wizard.principal_amount + wizard.interest_amount

    def action_pay(self):
        self.ensure_one()
        if self.mode == "installment" and not self.installment_id:
            raise UserError(_("Select an installment to record its repayment."))
        if self.mode == "payoff" and self.installment_id:
            raise UserError(_("A full payoff cannot be linked to only one installment."))
        self.loan_id._post_repayment(self.installment_id if self.mode == "installment" else self.env["sm.customer.loan.installment"], self.journal_id, self.date, self.interest_amount)
        return {"type": "ir.actions.act_window_close"}
