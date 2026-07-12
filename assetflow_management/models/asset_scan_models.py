from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class AssetLabelPrintWizard(models.TransientModel):
    _name = "asset.label.print.wizard"
    _description = "Asset Label Print Wizard"

    asset_id = fields.Many2one("asset.asset", required=True, ondelete="cascade")
    label_size = fields.Selection(
        [
            ("label_95_50", "Label - 95 x 50 mm"),
            ("label_100_50", "Label - 100 x 50 mm"),
            ("a4", "A4 Sheet"),
        ],
        string="Print Size",
        default="label_95_50",
        required=True,
    )

    def action_print_label(self):
        self.ensure_one()
        label_context = {"asset_label_size": self.label_size}
        report = self.env.ref("assetflow_management.action_report_asset_label").with_context(**label_context)
        return report.report_action(self.asset_id.with_context(**label_context))


class AssetScanWizard(models.TransientModel):
    _name = "asset.scan.wizard"
    _description = "Asset Scan Wizard"

    operation = fields.Selection(
        [
            ("open", "Open Asset"),
            ("allocate", "Allocate Asset"),
            ("return", "Return Asset"),
            ("audit", "Audit Asset"),
        ],
        default="open",
        required=True,
    )
    scan_input = fields.Text(required=True, string="QR / Asset Tag")
    employee_id = fields.Many2one("hr.employee", string="Allocate To")
    department_id = fields.Many2one("hr.department")
    expected_return_date = fields.Date()
    reason = fields.Text()
    audit_cycle_id = fields.Many2one("asset.audit.cycle", string="Audit Cycle")
    audit_status = fields.Selection(
        [("verified", "Verified"), ("missing", "Missing"), ("damaged", "Damaged")],
        default="verified",
        required=True,
    )
    actual_location = fields.Char()
    notes = fields.Text()

    @api.constrains("operation", "employee_id", "audit_cycle_id")
    def _check_required_inputs(self):
        for record in self:
            if record.operation == "allocate" and not record.employee_id:
                raise ValidationError(_("Select an employee for allocation."))
            if record.operation == "audit" and not record.audit_cycle_id:
                raise ValidationError(_("Select an audit cycle for audit update."))

    def _extract_asset(self):
        self.ensure_one()
        raw = (self.scan_input or "").strip()
        if not raw:
            raise ValidationError(_("Scan input is required."))
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        asset_tag = False
        serial = False
        for line in lines:
            lower_line = line.lower()
            if lower_line.startswith("asset tag:"):
                asset_tag = line.split(":", 1)[1].strip()
            elif lower_line.startswith("serial number:"):
                serial = line.split(":", 1)[1].strip()
        if not asset_tag and raw:
            first_token = lines[0] if lines else raw
            if first_token.upper().startswith("AF-"):
                asset_tag = first_token.split()[0].strip()
        Asset = self.env["asset.asset"]
        asset = False
        if asset_tag:
            asset = Asset.search([("asset_tag", "=ilike", asset_tag)], limit=1)
        if not asset and serial:
            asset = Asset.search([("serial_number", "=ilike", serial)], limit=1)
        if not asset:
            asset = Asset.search(
                ["|", ("asset_tag", "=ilike", raw), ("serial_number", "=ilike", raw)],
                limit=1,
            )
        if not asset:
            raise ValidationError(_("No asset found for scanned value."))
        return asset

    def action_process_scan(self):
        self.ensure_one()
        asset = self._extract_asset()

        if self.operation == "open":
            return asset.action_open_asset_form()

        if self.operation == "allocate":
            request_type = "transfer" if asset.current_holder_id else "allocate"
            vals = {
                "asset_id": asset.id,
                "request_type": request_type,
                "employee_id": self.employee_id.id,
                "department_id": self.department_id.id or self.employee_id.department_id.id or asset.department_id.id,
                "expected_return_date": self.expected_return_date,
                "reason": self.reason or _("Created from scan desk."),
            }
            allocation = self.env["asset.asset.allocation"].create(vals)
            allocation.action_submit()
            if allocation.can_approve:
                allocation.action_approve()
            return allocation.get_form_action()

        if self.operation == "return":
            if not asset.current_holder_id:
                raise ValidationError(_("This asset is not currently allocated."))
            allocation = self.env["asset.asset.allocation"].create(
                {
                    "asset_id": asset.id,
                    "request_type": "return",
                    "from_employee_id": asset.current_holder_id.id,
                    "employee_id": asset.current_holder_id.id,
                    "department_id": asset.department_id.id,
                    "reason": self.reason or _("Returned from scan desk."),
                    "condition_check_in": "good",
                    "return_notes": self.notes,
                }
            )
            allocation.action_mark_returned()
            return allocation.get_form_action()

        line = self.env["asset.audit.line"].search(
            [
                ("cycle_id", "=", self.audit_cycle_id.id),
                ("asset_id", "=", asset.id),
            ],
            limit=1,
        )
        if not line:
            line = self.env["asset.audit.line"].create(
                {
                    "cycle_id": self.audit_cycle_id.id,
                    "asset_id": asset.id,
                    "expected_location": asset.location,
                }
            )
        line.write(
            {
                "actual_location": self.actual_location or asset.location,
                "verification_status": self.audit_status,
                "notes": self.notes,
            }
        )
        if self.audit_cycle_id.state == "draft":
            self.audit_cycle_id.action_start()
        return self.audit_cycle_id.get_form_action()
