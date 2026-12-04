import math

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError


class CustomerLoan(models.Model):
    _name = "sm.customer.loan"
    _description = "Customer or Vendor Loan"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(default=lambda self: _("New"), required=True, readonly=True, copy=False)
    loan_type = fields.Selection([("customer", "Customer Loan"), ("vendor", "Vendor / Bank Loan")], default="customer", required=True, tracking=True)
    partner_id = fields.Many2one("res.partner", string="Borrower / Lender", required=True, check_company=True, tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.company.currency_id)
    user_id = fields.Many2one("res.users", string="Responsible", required=True, default=lambda self: self.env.user, check_company=True)
    loan_amount = fields.Monetary(string="Loan Amount", required=True, tracking=True)
    annual_rate = fields.Float(string="Annual Interest (%)", digits=(16, 6), default=0, tracking=True)
    installment_count = fields.Integer(string="Number of Installments", default=12, required=True, tracking=True)
    start_date = fields.Date(string="Loan Date", required=True, default=fields.Date.context_today, tracking=True)
    interval_number = fields.Integer(string="Installment Interval", default=1, required=True)
    interval_unit = fields.Selection([("months", "Months"), ("years", "Years"), ("days", "Days")], default="months", required=True)
    advanced_intervals = fields.Boolean(compute="_compute_advanced_intervals")
    journal_id = fields.Many2one("account.journal", string="Repayment Journal", check_company=True)
    principal_account_id = fields.Many2one("account.account", string="Loan Principal Account", check_company=True)
    repayment_account_id = fields.Many2one("account.account", string="Repayment Bank / Cash Account", check_company=True)
    interest_account_id = fields.Many2one("account.account", string="Interest Income / Expense Account", check_company=True)
    processing_fee = fields.Monetary(help="Reference amount only. Not included in installments or repayment entries.")
    notes = fields.Html()
    stage = fields.Selection([("draft", "To Request"), ("waiting", "Waiting for Approval"), ("approved", "Confirmed"), ("cancel", "Cancelled")], default="draft", required=True, readonly=True, copy=False)
    state = fields.Selection([("draft", "To Request"), ("waiting", "Waiting for Approval"), ("approved", "Confirmed"), ("cancel", "Cancelled"), ("done", "Done")], compute="_compute_totals", store=True, tracking=True)
    approved_by = fields.Many2one("res.users", readonly=True, copy=False)
    approved_on = fields.Datetime(readonly=True, copy=False)
    installment_ids = fields.One2many("sm.customer.loan.installment", "loan_id", string="Installments", copy=False)
    move_ids = fields.One2many("account.move", "sm_customer_loan_id", string="Repayment Entries", copy=False)
    move_count = fields.Integer(compute="_compute_move_count")
    scheduled_interest = fields.Monetary(compute="_compute_totals", store=True)
    scheduled_total = fields.Monetary(compute="_compute_totals", store=True)
    paid_principal = fields.Monetary(compute="_compute_totals", store=True)
    paid_interest = fields.Monetary(compute="_compute_totals", store=True)
    total_paid = fields.Monetary(compute="_compute_totals", store=True)
    remaining_principal = fields.Monetary(compute="_compute_totals", store=True)

    def _compute_advanced_intervals(self):
        enabled = self.env["ir.config_parameter"].sudo().get_param("sm_customer_loan.advanced_intervals", "False") in ("True", "1", True)
        for loan in self:
            loan.advanced_intervals = enabled

    @api.depends("move_ids")
    def _compute_move_count(self):
        for loan in self:
            loan.move_count = len(loan.move_ids)

    @api.depends("stage", "loan_amount", "installment_ids.principal_amount", "installment_ids.interest_amount", "installment_ids.is_paid", "installment_ids.paid_interest_amount")
    def _compute_totals(self):
        for loan in self:
            paid = loan.installment_ids.filtered("is_paid")
            loan.scheduled_interest = sum(loan.installment_ids.mapped("interest_amount"))
            loan.scheduled_total = loan.loan_amount + loan.scheduled_interest
            loan.paid_principal = sum(paid.mapped("principal_amount"))
            loan.paid_interest = sum(paid.mapped("paid_interest_amount"))
            loan.total_paid = loan.paid_principal + loan.paid_interest
            loan.remaining_principal = max(loan.loan_amount - loan.paid_principal, 0)
            loan.state = "done" if loan.stage == "approved" and loan.installment_ids and len(paid) == len(loan.installment_ids) else loan.stage

    @api.constrains("loan_amount", "annual_rate", "installment_count", "interval_number", "interval_unit", "start_date", "processing_fee")
    def _check_terms(self):
        for loan in self:
            if not math.isfinite(loan.loan_amount) or loan.loan_amount <= 0:
                raise ValidationError(_("Loan amount must be positive and finite."))
            if not math.isfinite(loan.annual_rate) or loan.annual_rate < 0:
                raise ValidationError(_("Annual interest must be a non-negative finite number."))
            if not 1 <= loan.installment_count <= 1200 or loan.interval_number < 1:
                raise ValidationError(_("Use 1 to 1200 installments and a positive interval."))
            if not math.isfinite(loan.processing_fee) or loan.processing_fee < 0:
                raise ValidationError(_("Processing fee must be a non-negative finite number."))
            if loan.start_date:
                try:
                    loan.start_date + relativedelta(**{loan.interval_unit: loan.interval_number * loan.installment_count})
                except (ValueError, OverflowError):
                    raise ValidationError(_("The installment schedule extends beyond the supported calendar range."))

    @api.model_create_multi
    def create(self, vals_list):
        protected = {"stage", "state", "approved_by", "approved_on", "installment_ids", "move_ids"}
        for vals in vals_list:
            if protected.intersection(vals):
                raise AccessError(_("Use the loan workflow buttons to change approval or repayment records."))
            if not vals.get("name") or vals["name"] == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code("sm.customer.loan") or _("New")
        return super().create(vals_list)

    def write(self, vals):
        if {"stage", "state", "approved_by", "approved_on", "installment_ids", "move_ids", "name"}.intersection(vals):
            raise AccessError(_("Use the loan workflow buttons to change approval or repayment records."))
        terms = {"loan_type", "partner_id", "company_id", "currency_id", "loan_amount", "annual_rate", "installment_count", "start_date", "interval_number", "interval_unit", "journal_id", "principal_account_id", "repayment_account_id", "interest_account_id", "processing_fee"}
        if terms.intersection(vals) and any(loan.stage != "draft" for loan in self):
            raise UserError(_("Loan terms and accounts can only be changed before submission."))
        if "user_id" in vals and not self.env.user.has_group("sm_customer_loan.group_loan_manager"):
            raise AccessError(_("Only a loan manager may change the responsible user."))
        result = super().write(vals)
        if terms.intersection(vals):
            for loan in self:
                if loan.installment_ids:
                    loan.installment_ids.sudo().unlink()
        return result

    def unlink(self):
        if any(loan.stage not in ("draft", "cancel") or loan.move_ids for loan in self):
            raise UserError(_("Only unsubmitted or cancelled loans without journal entries may be deleted."))
        return super().unlink()

    def copy(self, default=None):
        self.ensure_one()
        values = dict(default or {})
        values.update(name=_("New"), stage=False, state=False, approved_by=False, approved_on=False)
        data = self.copy_data(values)[0]
        for field in ("stage", "state", "approved_by", "approved_on", "installment_ids", "move_ids"):
            data.pop(field, None)
        return self.create(data)

    def _lock(self):
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM sm_customer_loan WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        self.installment_ids.invalidate_recordset()
        self.check_access("write")

    def _manager(self):
        if not self.env.user.has_group("sm_customer_loan.group_loan_manager"):
            raise AccessError(_("Only a loan manager may approve, cancel or reset a loan."))

    def _write_stage(self, values):
        return super().write(values)

    def _check_accounts(self):
        self.ensure_one()
        if not self.journal_id or not self.principal_account_id or not self.repayment_account_id:
            raise UserError(_("Configure the repayment journal, loan principal account and repayment account."))
        if self.annual_rate and not self.interest_account_id:
            raise UserError(_("Configure the interest income or expense account."))
        accounts = self.principal_account_id | self.repayment_account_id | self.interest_account_id
        if len(accounts) != 2 + bool(self.interest_account_id):
            raise UserError(_("Principal, repayment and interest accounts must be different."))
        if any(account.account_type == "off_balance" for account in accounts):
            raise UserError(_("Off-balance accounts cannot be used for loan repayments."))
        self._check_company()

    def action_calculate(self):
        self._lock()
        if self.stage != "draft":
            raise UserError(_("Calculate installments before submitting the loan."))
        if not self.advanced_intervals and (self.interval_number != 1 or self.interval_unit != "months"):
            raise UserError(_("Enable Advanced Installment Intervals in Accounting Settings first."))
        self._check_terms()
        years = self.interval_number / {"months": 12, "years": 1, "days": 365}[self.interval_unit]
        rate = self.annual_rate / 100 * years
        if not math.isfinite(rate):
            raise UserError(_("The interest rate or interval is too large to calculate."))
        payment = self.loan_amount * rate / -math.expm1(-self.installment_count * math.log1p(rate)) if rate else self.loan_amount / self.installment_count
        if not math.isfinite(payment):
            raise UserError(_("The installment amount is too large to calculate."))
        remaining = self.currency_id.round(self.loan_amount)
        values = []
        for number in range(1, self.installment_count + 1):
            interest = self.currency_id.round(remaining * rate)
            principal = remaining if number == self.installment_count else min(self.currency_id.round(payment - interest), remaining)
            if principal <= 0 or not math.isfinite(principal + interest):
                raise UserError(_("The installment principal rounds to zero. Increase the loan amount or reduce its duration."))
            remaining = self.currency_id.round(remaining - principal)
            values.append({"loan_id": self.id, "sequence": number, "due_date": self.start_date + relativedelta(**{self.interval_unit: number * self.interval_number}), "principal_amount": principal, "interest_amount": interest, "remaining_principal": remaining})
        self.installment_ids.sudo().unlink()
        self.env["sm.customer.loan.installment"].sudo().create(values)
        return True

    def action_clear(self):
        self._lock()
        if self.stage != "draft":
            raise UserError(_("Clear installments before submitting the loan."))
        self.installment_ids.sudo().unlink()
        return True

    def action_request(self):
        self._lock()
        if self.stage != "draft":
            raise UserError(_("Only a draft loan may be submitted."))
        if not self.installment_ids:
            self.action_calculate()
        self._check_accounts()
        self._write_stage({"stage": "waiting"})
        return True

    def action_approve(self):
        self._manager()
        self._lock()
        if self.stage != "waiting":
            raise UserError(_("Submit the loan before approving it."))
        self._check_accounts()
        self._write_stage({"stage": "approved", "approved_by": self.env.user.id, "approved_on": fields.Datetime.now()})
        return True

    def action_cancel(self):
        self._manager()
        self._lock()
        if self.installment_ids.filtered("is_paid"):
            raise UserError(_("Reverse posted repayment entries before cancelling the loan."))
        self._write_stage({"stage": "cancel"})
        return True

    def action_draft(self):
        self._manager()
        self._lock()
        if self.stage != "cancel" or self.installment_ids.filtered("is_paid"):
            raise UserError(_("Only a cancelled loan without active repayments may be reset."))
        self._write_stage({"stage": "draft", "approved_by": False, "approved_on": False})
        return True

    def action_payoff(self):
        self.check_access("write")
        self.ensure_one()
        if self.state != "approved":
            raise UserError(_("Only a confirmed loan with unpaid principal may be settled."))
        return {"type": "ir.actions.act_window", "name": _("Pay Full Loan"), "res_model": "sm.customer.loan.payment", "view_mode": "form", "target": "new", "context": {"default_loan_id": self.id, "default_mode": "payoff"}}

    def action_entries(self):
        self.ensure_one()
        self.check_access("read")
        return {"type": "ir.actions.act_window", "name": _("Loan Repayment Entries"), "res_model": "account.move", "view_mode": "list,form", "domain": [("sm_customer_loan_id", "=", self.id)], "context": {"create": False}}

    def _post_repayment(self, installment, journal, date, payoff_interest=0):
        self._lock()
        if self.stage != "approved" or self.state == "done":
            raise UserError(_("Confirm the loan before recording a repayment."))
        if installment:
            installment.check_access("read")
            if installment.loan_id != self or installment.is_paid:
                raise UserError(_("This installment is not an unpaid installment of the selected loan."))
            lines = installment
            interest = installment.interest_amount
        else:
            lines = self.installment_ids.filtered(lambda line: not line.is_paid).sorted("sequence")
            interest = self.currency_id.round(payoff_interest)
        if not lines:
            raise UserError(_("There are no unpaid installments."))
        if not math.isfinite(interest) or interest < 0:
            raise UserError(_("Repayment interest must be a non-negative finite amount."))
        self._check_accounts()
        if interest and not self.interest_account_id:
            raise UserError(_("Configure an interest account before charging interest."))
        if journal.company_id != self.company_id or not journal.active:
            raise UserError(_("Select an active repayment journal from the loan company."))
        if journal.currency_id and journal.currency_id != self.currency_id:
            raise UserError(_("The journal currency must match the loan currency."))
        principal = self.currency_id.round(sum(lines.mapped("principal_amount")))
        company_currency = self.company_id.currency_id
        principal_balance = self.currency_id._convert(principal, company_currency, self.company_id, date)
        total_balance = self.currency_id._convert(principal + interest, company_currency, self.company_id, date)
        direction = 1 if self.loan_type == "customer" else -1
        label = _("%(loan)s / installment %(number)s", loan=self.name, number=installment.sequence) if installment else _("%(loan)s / early payoff", loan=self.name)

        def entry(account, amount, balance):
            return fields.Command.create({"name": label, "account_id": account.id, "partner_id": self.partner_id.id, "currency_id": self.currency_id.id, "amount_currency": amount, "debit": max(balance, 0), "credit": max(-balance, 0), "date_maturity": date if account.account_type in ("asset_receivable", "liability_payable") else False})

        entries = [entry(self.repayment_account_id, direction * (principal + interest), direction * total_balance), entry(self.principal_account_id, -direction * principal, -direction * principal_balance)]
        if interest:
            entries.append(entry(self.interest_account_id, -direction * interest, -direction * (total_balance - principal_balance)))
        move = self.env["account.move"].with_company(self.company_id).create({"move_type": "entry", "date": date, "journal_id": journal.id, "currency_id": self.currency_id.id, "ref": label, "sm_customer_loan_id": self.id, "line_ids": entries})
        move.action_post()
        remaining_interest = interest
        cumulative_principal = 0
        for index, line in enumerate(lines):
            cumulative_principal += line.principal_amount
            target_interest = self.currency_id.round(interest * cumulative_principal / principal)
            allocated = remaining_interest if index == len(lines) - 1 else min(max(self.currency_id.round(target_interest - (interest - remaining_interest)), 0), remaining_interest)
            remaining_interest = self.currency_id.round(remaining_interest - allocated)
            line.sudo().write({"move_id": move.id, "paid_interest_amount": allocated, "payment_date": date, "early_settlement": not bool(installment)})
        self.message_post(body=_("Repayment %(entry)s recorded: principal %(principal)s and interest %(interest)s.", entry=move.name, principal=principal, interest=interest))
        return move


class CustomerLoanInstallment(models.Model):
    _name = "sm.customer.loan.installment"
    _description = "Customer or Vendor Loan Installment"
    _order = "due_date, sequence, id"
    _rec_name = "loan_id"
    _check_company_auto = True

    loan_id = fields.Many2one("sm.customer.loan", required=True, ondelete="cascade", index=True)
    partner_id = fields.Many2one(related="loan_id.partner_id", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    currency_id = fields.Many2one(related="loan_id.currency_id")
    loan_type = fields.Selection(related="loan_id.loan_type", store=True)
    sequence = fields.Integer(required=True)
    due_date = fields.Date(required=True)
    principal_amount = fields.Monetary(string="Principal", required=True)
    interest_amount = fields.Monetary(string="Interest", required=True)
    installment_amount = fields.Monetary(string="Installment", compute="_compute_amount")
    remaining_principal = fields.Monetary(string="Scheduled Principal Balance")
    move_id = fields.Many2one("account.move", string="Repayment Entry", check_company=True, ondelete="restrict", copy=False)
    paid_interest_amount = fields.Monetary(string="Interest Paid", copy=False)
    payment_date = fields.Date(copy=False)
    early_settlement = fields.Boolean(copy=False)
    is_paid = fields.Boolean(compute="_compute_state", store=True)
    state = fields.Selection([("draft", "Unpaid"), ("paid", "Paid")], compute="_compute_state", store=True)
    loan_state = fields.Selection(related="loan_id.state", string="Loan Status")

    @api.depends("principal_amount", "interest_amount")
    def _compute_amount(self):
        for line in self:
            line.installment_amount = line.principal_amount + line.interest_amount

    @api.depends("move_id.state", "move_id.reversal_move_ids.state")
    def _compute_state(self):
        for line in self:
            line.is_paid = line.move_id.state == "posted" and not line.move_id.reversal_move_ids.filtered(lambda move: move.state == "posted")
            line.state = "paid" if line.is_paid else "draft"

    def action_pay(self):
        self.ensure_one()
        self.check_access("read")
        self.loan_id.check_access("write")
        if self.is_paid or self.loan_id.state != "approved":
            raise UserError(_("Only an unpaid installment of a confirmed loan may be paid."))
        return {"type": "ir.actions.act_window", "name": _("Pay Installment"), "res_model": "sm.customer.loan.payment", "view_mode": "form", "target": "new", "context": {"default_loan_id": self.loan_id.id, "default_installment_id": self.id, "default_mode": "installment"}}
