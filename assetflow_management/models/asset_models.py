import base64
from io import BytesIO
from datetime import timedelta

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import email_split


class AssetFlowMailHelper(models.AbstractModel):
    _name = "assetflow.mail.helper"
    _description = "AssetFlow Mail Helper"

    def _collect_emails(self, *items):
        emails = []
        for item in items:
            if not item:
                continue
            if isinstance(item, str):
                emails.extend(email_split(item))
                continue
            if isinstance(item, (list, tuple, set)):
                emails.extend(self._collect_emails(*item))
                continue
            if hasattr(item, "ids") and len(item) > 1:
                emails.extend(self._collect_emails(*list(item)))
                continue
            model_name = getattr(item, "_name", "")
            if model_name == "hr.employee":
                emails.extend(email_split(item.work_email or ""))
                if item.user_id:
                    emails.extend(email_split(item.user_id.email or ""))
                continue
            if model_name == "res.users":
                emails.extend(email_split(item.email or ""))
                emails.extend(email_split(item.partner_id.email or ""))
                continue
            if model_name == "res.partner":
                emails.extend(email_split(item.email or ""))
                continue
        deduped = []
        seen = set()
        for email in emails:
            key = (email or "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                deduped.append(email.strip())
        return deduped

    def _follower_emails(self, record):
        partners = record.message_follower_ids.mapped("partner_id")
        return self._collect_emails(partners)

    def _render_report_attachment(self, record, report_xmlid):
        report = self.env.ref(report_xmlid, raise_if_not_found=False)
        if not report:
            return False
        pdf_content, _content_type = report.sudo()._render_qweb_pdf(report.report_name, res_ids=record.ids)
        return self.env["ir.attachment"].sudo().create(
            {
                "name": "%s.pdf" % (record.display_name.replace("/", "-")),
                "type": "binary",
                "datas": base64.b64encode(pdf_content),
                "mimetype": "application/pdf",
                "res_model": record._name,
                "res_id": record.id,
            }
        )

    def send_workflow_email(self, record, template_xmlid, report_xmlid, recipient_emails, event_label):
        recipient_list = self._collect_emails(recipient_emails, self._follower_emails(record))
        if not recipient_list:
            return False
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        if not template:
            return False
        attachment = self._render_report_attachment(record, report_xmlid) if report_xmlid else False
        email_values = {
            "email_to": ",".join(recipient_list),
            "subject": "%s | %s" % (event_label, record.display_name),
            "email_from": self.env.user.email_formatted or self.env.company.email_formatted or "",
        }
        if attachment:
            email_values["attachment_ids"] = [(4, attachment.id)]
        template.with_context(assetflow_event_label=event_label).sudo().send_mail(
            record.id,
            force_send=True,
            email_values=email_values,
        )
        return True


class AssetCategory(models.Model):
    _name = "asset.asset.category"
    _description = "Asset Category"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name"

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    description = fields.Text()
    warranty_months = fields.Integer()
    manager_user_id = fields.Many2one("res.users", string="Default Asset Manager", tracking=True)
    department_head_user_id = fields.Many2one("res.users", string="Default Department Head", tracking=True)
    asset_count = fields.Integer(compute="_compute_asset_count")

    _sql_constraints = [
        ("asset_asset_category_name_uniq", "unique(name)", "Category name must be unique."),
        ("asset_asset_category_code_uniq", "unique(code)", "Category code must be unique."),
    ]

    def _compute_asset_count(self):
        grouped = self.env["asset.asset"].read_group(
            [("category_id", "in", self.ids)],
            ["category_id"],
            ["category_id"],
        )
        mapped = {row["category_id"][0]: row["category_id_count"] for row in grouped}
        for record in self:
            record.asset_count = mapped.get(record.id, 0)


class AssetAsset(models.Model):
    _name = "asset.asset"
    _description = "Managed Asset"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "asset_tag desc, id desc"

    name = fields.Char(required=True, tracking=True)
    asset_tag = fields.Char(readonly=True, copy=False, tracking=True, default="New")
    serial_number = fields.Char(tracking=True)
    category_id = fields.Many2one("asset.asset.category", required=True, tracking=True)
    department_id = fields.Many2one("hr.department", tracking=True)
    manager_id = fields.Many2one("hr.employee", string="Asset Manager", tracking=True)
    location = fields.Char(tracking=True)
    acquisition_date = fields.Date(tracking=True)
    acquisition_cost = fields.Float(tracking=True)
    condition_state = fields.Selection(
        [
            ("new", "New"),
            ("good", "Good"),
            ("fair", "Fair"),
            ("damaged", "Damaged"),
        ],
        default="good",
        tracking=True,
    )
    lifecycle_state = fields.Selection(
        [
            ("available", "Available"),
            ("allocated", "Allocated"),
            ("reserved", "Reserved"),
            ("maintenance", "Under Maintenance"),
            ("lost", "Lost"),
            ("retired", "Retired"),
            ("disposed", "Disposed"),
        ],
        default="available",
        required=True,
        tracking=True,
    )
    is_bookable = fields.Boolean(string="Shared / Bookable", tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    notes = fields.Html()
    qr_payload = fields.Text(readonly=True, copy=False)
    qr_image = fields.Binary(readonly=True, copy=False, attachment=False)
    overdue_allocation_count = fields.Integer(compute="_compute_overdue_allocation_count")
    allocation_ids = fields.One2many("asset.asset.allocation", "asset_id")
    booking_ids = fields.One2many("asset.asset.booking", "asset_id")
    maintenance_ids = fields.One2many("asset.maintenance.request", "asset_id")
    audit_line_ids = fields.One2many("asset.audit.line", "asset_id")
    current_allocation_id = fields.Many2one(
        "asset.asset.allocation",
        compute="_compute_current_allocation",
        string="Current Allocation",
    )
    current_holder_id = fields.Many2one(
        "hr.employee",
        compute="_compute_current_allocation",
        string="Current Holder",
    )

    _sql_constraints = [
        ("asset_asset_asset_tag_uniq", "unique(asset_tag)", "Asset tag must be unique."),
    ]

    def _compute_overdue_allocation_count(self):
        for asset in self:
            asset.overdue_allocation_count = len(asset.allocation_ids.filtered(lambda allocation: allocation.is_overdue))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("asset_tag") or vals.get("asset_tag") == "New":
                vals["asset_tag"] = self.env["ir.sequence"].next_by_code("asset.asset") or "New"
        records = super().create(vals_list)
        for record in records:
            record._refresh_qr_code()
        return records

    def write(self, vals):
        result = super().write(vals)
        qr_fields = {
            "name",
            "asset_tag",
            "serial_number",
            "category_id",
            "department_id",
            "location",
        }
        if qr_fields.intersection(vals.keys()):
            for record in self:
                record._refresh_qr_code()
        return result

    def _compute_current_allocation(self):
        active_states = ("approved", "active")
        for asset in self:
            allocation = self.env["asset.asset.allocation"].search(
                [
                    ("asset_id", "=", asset.id),
                    ("state", "in", active_states),
                    ("request_type", "in", ("allocate", "transfer")),
                ],
                order="approval_date desc, id desc",
                limit=1,
            )
            asset.current_allocation_id = allocation
            asset.current_holder_id = allocation.employee_id

    def _set_post_maintenance_state(self):
        for asset in self:
            active_allocation = self.env["asset.asset.allocation"].search(
                [
                    ("asset_id", "=", asset.id),
                    ("state", "in", ("approved", "active")),
                    ("request_type", "in", ("allocate", "transfer")),
                ],
                limit=1,
            )
            active_booking = self.env["asset.asset.booking"].search_count(
                [
                    ("asset_id", "=", asset.id),
                    ("state", "in", ("confirmed", "ongoing")),
                ]
            )
            if active_allocation:
                asset.lifecycle_state = "allocated"
            elif active_booking:
                asset.lifecycle_state = "reserved"
            elif asset.lifecycle_state not in ("lost", "retired", "disposed"):
                asset.lifecycle_state = "available"

    def _log_activity(self, activity_type, message, **extra_vals):
        log_model = self.env["asset.activity.log"]
        for asset in self:
            vals = {
                "name": message,
                "activity_type": activity_type,
                "asset_id": asset.id,
                "department_id": asset.department_id.id,
                "performed_by_id": self.env.user.employee_id.id,
                "details": message,
            }
            vals.update(extra_vals)
            log_model.create(vals)

    def _build_qr_payload(self):
        self.ensure_one()
        return "\n".join(
            [
                "ASSETFLOW QR",
                "Asset Tag: %s" % (self.asset_tag or "-"),
                "Asset Name: %s" % (self.name or "-"),
                "Serial Number: %s" % (self.serial_number or "-"),
                "Category: %s" % (self.category_id.display_name or "-"),
                "Department: %s" % (self.department_id.display_name or "-"),
                "Location: %s" % (self.location or "-"),
            ]
        )

    def _generate_qr_image(self):
        self.ensure_one()
        payload = self._build_qr_payload()
        png = self.env["ir.actions.report"].barcode(
            "QR",
            payload,
            width=320,
            height=320,
            barLevel="M",
        )
        return payload, base64.b64encode(png).decode()

    def _refresh_qr_code(self):
        for record in self:
            payload, image = record._generate_qr_image()
            super(AssetAsset, record).write(
                {
                    "qr_payload": payload,
                    "qr_image": image,
                }
            )

    def action_open_label_print_wizard(self):
        self.ensure_one()
        if not self.asset_tag:
            raise ValidationError(_("Save the asset before printing the label."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Print Asset Label"),
            "res_model": "asset.label.print.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_asset_id": self.id,
            },
        }

    def action_open_asset_form(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.display_name,
            "res_model": "asset.asset",
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }


class AssetAllocation(models.Model):
    _name = "asset.asset.allocation"
    _description = "Asset Allocation and Transfer"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "request_date desc, id desc"

    name = fields.Char(readonly=True, copy=False, default="New", tracking=True)
    asset_id = fields.Many2one("asset.asset", required=True, tracking=True)
    request_type = fields.Selection(
        [
            ("allocate", "Allocate"),
            ("transfer", "Transfer"),
            ("return", "Return"),
        ],
        required=True,
        default="allocate",
        tracking=True,
    )
    employee_id = fields.Many2one("hr.employee", string="Employee", tracking=True)
    department_id = fields.Many2one("hr.department", tracking=True)
    from_employee_id = fields.Many2one("hr.employee", string="From Employee", tracking=True)
    requested_by_id = fields.Many2one(
        "hr.employee",
        default=lambda self: self.env.user.employee_id,
        string="Requested By",
        tracking=True,
    )
    approver_id = fields.Many2one("hr.employee", tracking=True)
    expected_return_date = fields.Date(tracking=True)
    actual_return_date = fields.Date(tracking=True)
    reason = fields.Text(tracking=True)
    return_notes = fields.Text(tracking=True)
    condition_check_in = fields.Selection(
        [
            ("good", "Good"),
            ("fair", "Fair"),
            ("damaged", "Damaged"),
        ],
        tracking=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("requested", "Requested"),
            ("approved", "Approved"),
            ("active", "Active"),
            ("returned", "Returned"),
            ("rejected", "Rejected"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        tracking=True,
    )
    request_date = fields.Datetime(default=fields.Datetime.now, tracking=True)
    approval_date = fields.Datetime(tracking=True)
    is_overdue = fields.Boolean(compute="_compute_is_overdue", search="_search_is_overdue")
    can_approve = fields.Boolean(compute="_compute_can_approve")
    near_return_notification_date = fields.Date(copy=False)
    overdue_notification_date = fields.Date(copy=False)

    @api.depends("expected_return_date", "actual_return_date", "state")
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for record in self:
            record.is_overdue = bool(
                record.expected_return_date
                and record.state in ("approved", "active")
                and not record.actual_return_date
                and record.expected_return_date < today
            )

    def _search_is_overdue(self, operator, value):
        today = fields.Date.context_today(self)
        domain = [
            ("expected_return_date", "<", today),
            ("actual_return_date", "=", False),
            ("state", "in", ("approved", "active")),
        ]
        if (operator, value) in (("=", True), ("!=", False)):
            return domain
        return ["!"] + domain

    def _compute_can_approve(self):
        user = self.env.user
        for record in self:
            same_department = bool(
                record.department_id
                and record.department_id.id in user.assetflow_department_ids.ids
            )
            category_managed = bool(
                record.asset_id.category_id
                and record.asset_id.category_id.id in user.assetflow_category_ids.ids
            )
            record.can_approve = bool(
                user.has_group("base.group_system")
                or user.has_group("assetflow_management.group_assetflow_admin")
                or user.has_group("assetflow_management.group_assetflow_manager")
                or (user.has_group("assetflow_management.group_assetflow_department_head") and same_department)
                or category_managed
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("asset.asset.allocation") or "New"
        records = super().create(vals_list)
        for record in records:
            if record.request_type in ("transfer", "return") and not record.from_employee_id:
                record.from_employee_id = record.asset_id.current_holder_id
        return records

    @api.constrains("asset_id", "request_type", "employee_id", "department_id")
    def _check_request_targets(self):
        for record in self:
            if record.request_type in ("allocate", "transfer") and not (record.employee_id or record.department_id):
                raise ValidationError("Allocation and transfer requests need an employee or department.")
            if record.request_type == "return" and not record.asset_id.current_holder_id:
                raise ValidationError("Return can only be raised for an allocated asset.")

    def action_submit(self):
        for record in self:
            if record.state != "draft":
                continue
            if record.request_type in ("allocate", "transfer"):
                record._validate_asset_availability()
            record.state = "requested"
            record.asset_id._log_activity(
                "allocation",
                "%s request submitted for %s" % (record.request_type.title(), record.asset_id.display_name),
                employee_id=record.employee_id.id or False,
            )
            record._send_workflow_email("Allocation Request Submitted")

    def action_approve(self):
        for record in self:
            if record.state != "requested":
                continue
            if not record.can_approve:
                raise ValidationError("You do not have approval access for this request.")
            record._apply_approval()
            record.asset_id._log_activity(
                "allocation",
                "%s approved for %s" % (record.request_type.title(), record.asset_id.display_name),
                employee_id=record.employee_id.id or False,
            )
            record._send_workflow_email("Allocation Request Approved")

    def action_reject(self):
        for record in self:
            record.asset_id._log_activity(
                "alert",
                "%s request rejected for %s" % (record.request_type.title(), record.asset_id.display_name),
                employee_id=record.employee_id.id or False,
                severity="warning",
            )
            record.state = "rejected"
            record._send_workflow_email("Allocation Request Rejected")

    def action_mark_returned(self):
        for record in self:
            if record.request_type != "return":
                raise ValidationError("Only return requests can be marked returned.")
            if record.state not in ("requested", "approved", "active"):
                continue
            record.actual_return_date = fields.Date.context_today(record)
            record.state = "returned"
            record.asset_id.lifecycle_state = "available"
            if record.condition_check_in:
                record.asset_id.condition_state = record.condition_check_in
            record.asset_id._log_activity(
                "return",
                "Return completed for %s" % record.asset_id.display_name,
                employee_id=record.from_employee_id.id or record.employee_id.id or False,
            )
            record._send_workflow_email("Asset Return Completed")

    def get_form_action(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.display_name,
            "res_model": "asset.asset.allocation",
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }

    def _validate_asset_availability(self):
        self.ensure_one()
        active_allocation = self.env["asset.asset.allocation"].search(
            [
                ("asset_id", "=", self.asset_id.id),
                ("state", "in", ("approved", "active")),
                ("request_type", "in", ("allocate", "transfer")),
                ("id", "!=", self.id),
            ],
            limit=1,
        )
        if active_allocation and self.request_type == "allocate":
            raise ValidationError(
                "This asset is already allocated to %s. Use a transfer request instead."
                % (active_allocation.employee_id.name or active_allocation.department_id.name)
            )
        if self.request_type == "transfer" and not active_allocation:
            raise ValidationError("Transfer can only be requested for an allocated asset.")
        if self.asset_id.lifecycle_state in ("maintenance", "lost", "retired", "disposed"):
            raise ValidationError("This asset is not available for allocation or transfer.")

    def _apply_approval(self):
        self.ensure_one()
        if self.request_type in ("allocate", "transfer"):
            self._validate_asset_availability()
            active_allocations = self.env["asset.asset.allocation"].search(
                [
                    ("asset_id", "=", self.asset_id.id),
                    ("state", "in", ("approved", "active")),
                    ("request_type", "in", ("allocate", "transfer")),
                    ("id", "!=", self.id),
                ]
            )
            active_allocations.write(
                {
                    "state": "returned",
                    "actual_return_date": fields.Date.context_today(self),
                }
            )
            self.state = "active"
            self.approval_date = fields.Datetime.now()
            self.approver_id = self.env.user.employee_id
            self.from_employee_id = active_allocations[:1].employee_id or self.from_employee_id
            self.asset_id.lifecycle_state = "allocated"
            return

        self.state = "approved"
        self.approval_date = fields.Datetime.now()
        self.approver_id = self.env.user.employee_id

    def _notification_recipient_emails(self):
        self.ensure_one()
        helper = self.env["assetflow.mail.helper"]
        return helper._collect_emails(
            self.requested_by_id,
            self.employee_id,
            self.from_employee_id,
            self.approver_id,
            self.asset_id.manager_id,
            self.asset_id.department_id.manager_id,
            self.asset_id.category_id.manager_user_id,
            self.asset_id.category_id.department_head_user_id,
            self.env.user,
        )

    def _send_workflow_email(self, event_label):
        helper = self.env["assetflow.mail.helper"]
        for record in self:
            helper.send_workflow_email(
                record,
                "assetflow_management.mail_template_asset_allocation_workflow",
                "assetflow_management.action_report_asset_allocation_workflow",
                record._notification_recipient_emails(),
                event_label,
            )

    def _get_workflow_pdf_title(self):
        self.ensure_one()
        return "%s Workflow Sheet" % dict(self._fields["request_type"].selection).get(self.request_type, "Allocation")

    def _get_workflow_pdf_asset_name(self):
        self.ensure_one()
        return self.asset_id.display_name or "-"

    def _get_workflow_pdf_status_label(self):
        self.ensure_one()
        return dict(self._fields["state"].selection).get(self.state, self.state)

    def _get_workflow_pdf_department_name(self):
        self.ensure_one()
        return self.department_id.display_name or self.asset_id.department_id.display_name or "-"

    def _get_workflow_pdf_contact_name(self):
        self.ensure_one()
        return self.employee_id.name or self.requested_by_id.name or "-"

    def _get_workflow_pdf_summary(self):
        self.ensure_one()
        return "%s request for %s is currently in %s state." % (
            dict(self._fields["request_type"].selection).get(self.request_type, "Allocation"),
            self.asset_id.display_name,
            dict(self._fields["state"].selection).get(self.state, self.state),
        )

    def _get_workflow_pdf_lines(self):
        self.ensure_one()
        return [
            ("Reference", self.name or "-"),
            ("Requested By", self.requested_by_id.name or "-"),
            ("Employee", self.employee_id.name or "-"),
            ("From Employee", self.from_employee_id.name or "-"),
            ("Department", self.department_id.display_name or "-"),
            ("Expected Return", str(self.expected_return_date or "-")),
            ("Actual Return", str(self.actual_return_date or "-")),
            ("Approver", self.approver_id.name or "-"),
            ("Reason", self.reason or "-"),
            ("Return Notes", self.return_notes or "-"),
        ]

    @api.model
    def cron_send_near_return_alerts(self):
        today = fields.Date.context_today(self)
        target_date = today + timedelta(days=2)
        records = self.search(
            [
                ("state", "in", ("approved", "active")),
                ("expected_return_date", ">=", today),
                ("expected_return_date", "<=", target_date),
            ]
        )
        for record in records:
            if record.near_return_notification_date == today:
                continue
            record._send_workflow_email("Asset Return Due Soon")
            record.near_return_notification_date = today

    @api.model
    def cron_send_overdue_alerts(self):
        today = fields.Date.context_today(self)
        records = self.search([("is_overdue", "=", True)])
        for record in records:
            if record.overdue_notification_date == today:
                continue
            record._send_workflow_email("Overdue Asset Return Alert")
            record.overdue_notification_date = today


class AssetBooking(models.Model):
    _name = "asset.asset.booking"
    _description = "Shared Asset Booking"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start_datetime desc, id desc"

    name = fields.Char(readonly=True, copy=False, default="New", tracking=True)
    asset_id = fields.Many2one(
        "asset.asset",
        required=True,
        domain=[("is_bookable", "=", True)],
        tracking=True,
    )
    employee_id = fields.Many2one(
        "hr.employee",
        default=lambda self: self.env.user.employee_id,
        required=True,
        tracking=True,
    )
    department_id = fields.Many2one("hr.department", tracking=True)
    purpose = fields.Char(required=True, tracking=True)
    start_datetime = fields.Datetime(required=True, tracking=True)
    end_datetime = fields.Datetime(required=True, tracking=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("confirmed", "Confirmed"),
            ("ongoing", "Ongoing"),
            ("completed", "Completed"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        tracking=True,
    )
    notes = fields.Text()
    can_manage = fields.Boolean(compute="_compute_can_manage")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("asset.asset.booking") or "New"
        return super().create(vals_list)

    @api.constrains("start_datetime", "end_datetime", "asset_id", "state")
    def _check_booking_window(self):
        for record in self:
            if not record.start_datetime or not record.end_datetime:
                continue
            if record.end_datetime <= record.start_datetime:
                raise ValidationError("End time must be after start time.")
            conflict = self.search(
                [
                    ("id", "!=", record.id),
                    ("asset_id", "=", record.asset_id.id),
                    ("state", "in", ("confirmed", "ongoing")),
                    ("start_datetime", "<", record.end_datetime),
                    ("end_datetime", ">", record.start_datetime),
                ],
                limit=1,
            )
            if record.state in ("confirmed", "ongoing") and conflict:
                raise ValidationError("This time slot overlaps with an existing confirmed booking.")

    def _compute_can_manage(self):
        user = self.env.user
        for record in self:
            record.can_manage = bool(
                user.has_group("base.group_system")
                or user.has_group("assetflow_management.group_assetflow_admin")
                or user.has_group("assetflow_management.group_assetflow_manager")
                or record.employee_id.user_id == user
                or (
                    record.department_id
                    and record.department_id.id in user.assetflow_department_ids.ids
                )
            )

    def action_confirm(self):
        for record in self:
            if not record.asset_id.is_bookable:
                raise ValidationError("Only shared assets can be booked.")
            if record.asset_id.lifecycle_state in ("maintenance", "lost", "retired", "disposed"):
                raise ValidationError("This asset cannot be booked in its current state.")
            record._check_booking_window()
            record.state = "confirmed"
            if record.asset_id.lifecycle_state == "available":
                record.asset_id.lifecycle_state = "reserved"
            record.asset_id._log_activity(
                "booking",
                "Booking confirmed for %s" % record.asset_id.display_name,
                employee_id=record.employee_id.id,
                department_id=record.department_id.id or False,
            )
            record._send_workflow_email("Resource Booking Confirmed")

    def action_cancel(self):
        for record in self:
            record.asset_id._log_activity(
                "booking",
                "Booking cancelled for %s" % record.asset_id.display_name,
                employee_id=record.employee_id.id,
                department_id=record.department_id.id or False,
                severity="warning",
            )
        self.write({"state": "cancelled"})
        self._send_workflow_email("Resource Booking Cancelled")
        self.mapped("asset_id")._set_post_maintenance_state()

    def action_mark_ongoing(self):
        self.write({"state": "ongoing"})
        self._send_workflow_email("Resource Booking Started")

    def action_complete(self):
        completed_records = self.filtered(lambda booking: booking.state in ("confirmed", "ongoing"))
        for record in self:
            record.asset_id._log_activity(
                "booking",
                "Booking completed for %s" % record.asset_id.display_name,
                employee_id=record.employee_id.id,
                department_id=record.department_id.id or False,
            )
        self.write({"state": "completed"})
        completed_records._send_workflow_email("Resource Booking Completed")
        self.mapped("asset_id")._set_post_maintenance_state()

    def _notification_recipient_emails(self):
        self.ensure_one()
        helper = self.env["assetflow.mail.helper"]
        return helper._collect_emails(
            self.employee_id,
            self.department_id.manager_id,
            self.asset_id.manager_id,
            self.asset_id.category_id.manager_user_id,
            self.asset_id.category_id.department_head_user_id,
            self.env.user,
        )

    def _send_workflow_email(self, event_label):
        helper = self.env["assetflow.mail.helper"]
        for record in self:
            helper.send_workflow_email(
                record,
                "assetflow_management.mail_template_asset_booking_workflow",
                "assetflow_management.action_report_asset_booking_workflow",
                record._notification_recipient_emails(),
                event_label,
            )

    def _get_workflow_pdf_title(self):
        self.ensure_one()
        return "Resource Booking Sheet"

    def _get_workflow_pdf_asset_name(self):
        self.ensure_one()
        return self.asset_id.display_name or "-"

    def _get_workflow_pdf_status_label(self):
        self.ensure_one()
        return dict(self._fields["state"].selection).get(self.state, self.state)

    def _get_workflow_pdf_department_name(self):
        self.ensure_one()
        return self.department_id.display_name or "-"

    def _get_workflow_pdf_contact_name(self):
        self.ensure_one()
        return self.employee_id.name or "-"

    def _get_workflow_pdf_summary(self):
        self.ensure_one()
        return "%s is booked from %s to %s for %s." % (
            self.asset_id.display_name,
            self.start_datetime,
            self.end_datetime,
            self.employee_id.name,
        )

    def _get_workflow_pdf_lines(self):
        self.ensure_one()
        return [
            ("Reference", self.name or "-"),
            ("Asset", self.asset_id.display_name or "-"),
            ("Booked By", self.employee_id.name or "-"),
            ("Department", self.department_id.display_name or "-"),
            ("Purpose", self.purpose or "-"),
            ("Start", str(self.start_datetime or "-")),
            ("End", str(self.end_datetime or "-")),
            ("Notes", self.notes or "-"),
        ]


class AssetMaintenanceRequest(models.Model):
    _name = "asset.maintenance.request"
    _description = "Asset Maintenance Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "request_date desc, id desc"

    name = fields.Char(readonly=True, copy=False, default="New", tracking=True)
    asset_id = fields.Many2one("asset.asset", required=True, tracking=True)
    requester_id = fields.Many2one(
        "hr.employee",
        default=lambda self: self.env.user.employee_id,
        required=True,
        tracking=True,
    )
    priority = fields.Selection(
        [("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")],
        default="medium",
        tracking=True,
    )
    issue_description = fields.Text(required=True, tracking=True)
    technician_name = fields.Char(tracking=True)
    technician_email = fields.Char(tracking=True)
    resolution_notes = fields.Text(tracking=True)
    request_date = fields.Datetime(default=fields.Datetime.now, tracking=True)
    approved_date = fields.Datetime(tracking=True)
    resolved_date = fields.Datetime(tracking=True)
    can_manage = fields.Boolean(compute="_compute_can_manage")
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("assigned", "Technician Assigned"),
            ("in_progress", "In Progress"),
            ("resolved", "Resolved"),
        ],
        default="pending",
        tracking=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("asset.maintenance.request") or "New"
        return super().create(vals_list)

    def _compute_can_manage(self):
        user = self.env.user
        for record in self:
            record.can_manage = bool(
                user.has_group("base.group_system")
                or user.has_group("assetflow_management.group_assetflow_admin")
                or user.has_group("assetflow_management.group_assetflow_manager")
                or (
                    record.asset_id.department_id
                    and record.asset_id.department_id.id in user.assetflow_department_ids.ids
                )
                or (
                    record.asset_id.category_id
                    and record.asset_id.category_id.id in user.assetflow_category_ids.ids
                )
            )

    def action_approve(self):
        for record in self:
            if not record.can_manage:
                raise ValidationError("You do not have approval access for this maintenance request.")
            record.state = "approved"
            record.approved_date = fields.Datetime.now()
            record.asset_id.lifecycle_state = "maintenance"
            record.asset_id._log_activity(
                "maintenance",
                "Maintenance approved for %s" % record.asset_id.display_name,
                employee_id=record.requester_id.id,
            )
            record._send_workflow_email("Maintenance Request Approved")

    def action_reject(self):
        for record in self:
            record.asset_id._log_activity(
                "alert",
                "Maintenance rejected for %s" % record.asset_id.display_name,
                employee_id=record.requester_id.id,
                severity="warning",
            )
            record.state = "rejected"
            record._send_workflow_email("Maintenance Request Rejected")

    def action_assign_technician(self):
        for record in self:
            if not record.technician_name or not record.technician_email:
                raise ValidationError("Enter technician name and technician email before assignment.")
            record.state = "assigned"
            record._send_workflow_email("Technician Assigned")

    def action_start(self):
        self.write({"state": "in_progress"})
        self._send_workflow_email("Maintenance Work Started")

    def action_resolve(self):
        for record in self:
            record.state = "resolved"
            record.resolved_date = fields.Datetime.now()
            record.asset_id._set_post_maintenance_state()
            record.asset_id._log_activity(
                "maintenance",
                "Maintenance resolved for %s" % record.asset_id.display_name,
                employee_id=record.requester_id.id,
            )
            record._send_workflow_email("Maintenance Resolved")

    def _notification_recipient_emails(self):
        self.ensure_one()
        helper = self.env["assetflow.mail.helper"]
        return helper._collect_emails(
            self.requester_id,
            self.asset_id.manager_id,
            self.asset_id.department_id.manager_id,
            self.asset_id.category_id.manager_user_id,
            self.asset_id.category_id.department_head_user_id,
            self.technician_email,
            self.env.user,
        )

    def _send_workflow_email(self, event_label):
        helper = self.env["assetflow.mail.helper"]
        for record in self:
            helper.send_workflow_email(
                record,
                "assetflow_management.mail_template_asset_maintenance_workflow",
                "assetflow_management.action_report_asset_maintenance_workflow",
                record._notification_recipient_emails(),
                event_label,
            )

    def _get_workflow_pdf_title(self):
        self.ensure_one()
        return "Maintenance Workflow Sheet"

    def _get_workflow_pdf_asset_name(self):
        self.ensure_one()
        return self.asset_id.display_name or "-"

    def _get_workflow_pdf_status_label(self):
        self.ensure_one()
        return dict(self._fields["state"].selection).get(self.state, self.state)

    def _get_workflow_pdf_department_name(self):
        self.ensure_one()
        return self.asset_id.department_id.display_name or "-"

    def _get_workflow_pdf_contact_name(self):
        self.ensure_one()
        return self.requester_id.name or self.technician_name or "-"

    def _get_workflow_pdf_summary(self):
        self.ensure_one()
        return "Maintenance request for %s is in %s state with priority %s." % (
            self.asset_id.display_name,
            dict(self._fields["state"].selection).get(self.state, self.state),
            dict(self._fields["priority"].selection).get(self.priority, self.priority),
        )

    def _get_workflow_pdf_lines(self):
        self.ensure_one()
        return [
            ("Reference", self.name or "-"),
            ("Requester", self.requester_id.name or "-"),
            ("Priority", dict(self._fields["priority"].selection).get(self.priority, self.priority)),
            ("Technician", self.technician_name or "-"),
            ("Technician Email", self.technician_email or "-"),
            ("Requested On", str(self.request_date or "-")),
            ("Approved On", str(self.approved_date or "-")),
            ("Resolved On", str(self.resolved_date or "-")),
            ("Issue", self.issue_description or "-"),
            ("Resolution", self.resolution_notes or "-"),
        ]


class AssetAuditCycle(models.Model):
    _name = "asset.audit.cycle"
    _description = "Asset Audit Cycle"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start_date desc, id desc"

    name = fields.Char(readonly=True, copy=False, default="New", tracking=True)
    scope_type = fields.Selection(
        [("department", "Department"), ("location", "Location"), ("all", "All Assets")],
        default="department",
        required=True,
        tracking=True,
    )
    department_id = fields.Many2one("hr.department", tracking=True)
    location = fields.Char(tracking=True)
    start_date = fields.Date(required=True, tracking=True)
    end_date = fields.Date(required=True, tracking=True)
    auditor_ids = fields.Many2many("hr.employee", string="Auditors", tracking=True)
    line_ids = fields.One2many("asset.audit.line", "cycle_id")
    state = fields.Selection(
        [("draft", "Draft"), ("in_progress", "In Progress"), ("closed", "Closed")],
        default="draft",
        tracking=True,
    )
    discrepancy_count = fields.Integer(compute="_compute_discrepancy_count")
    asset_count = fields.Integer(compute="_compute_asset_count")

    @api.depends("line_ids.verification_status")
    def _compute_discrepancy_count(self):
        for record in self:
            record.discrepancy_count = len(record.line_ids.filtered(lambda line: line.verification_status in ("missing", "damaged")))

    def _compute_asset_count(self):
        for record in self:
            record.asset_count = len(record.line_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("asset.audit.cycle") or "New"
        return super().create(vals_list)

    @api.constrains("start_date", "end_date")
    def _check_dates(self):
        for record in self:
            if record.end_date < record.start_date:
                raise ValidationError("Audit end date must be on or after start date.")

    def action_generate_lines(self):
        for record in self:
            if record.state == "closed":
                raise ValidationError("Closed audit cycles cannot be modified.")
            assets = self.env["asset.asset"].search(record._get_asset_domain())
            existing_asset_ids = set(record.line_ids.mapped("asset_id").ids)
            line_vals = []
            for asset in assets:
                if asset.id in existing_asset_ids:
                    continue
                line_vals.append(
                    {
                        "cycle_id": record.id,
                        "asset_id": asset.id,
                        "expected_location": asset.location,
                    }
                )
            if line_vals:
                self.env["asset.audit.line"].create(line_vals)

    def action_start(self):
        self.action_generate_lines()
        self.write({"state": "in_progress"})
        self._send_workflow_email("Audit Cycle Started")

    def action_close(self):
        for record in self:
            for line in record.line_ids:
                if line.verification_status == "missing":
                    line.asset_id.lifecycle_state = "lost"
                elif line.verification_status == "damaged":
                    line.asset_id.condition_state = "damaged"
                line.asset_id._log_activity(
                    "audit",
                    "Audit closed for %s with status %s" % (
                        line.asset_id.display_name,
                        dict(line._fields["verification_status"].selection).get(line.verification_status),
                    ),
                    department_id=line.asset_id.department_id.id or False,
                    severity="warning" if line.verification_status in ("missing", "damaged") else "info",
                )
            record.state = "closed"
            record._send_workflow_email("Audit Cycle Closed")

    def _get_asset_domain(self):
        self.ensure_one()
        domain = [("active", "=", True)]
        if self.scope_type == "department" and self.department_id:
            domain.append(("department_id", "=", self.department_id.id))
        elif self.scope_type == "location" and self.location:
            domain.append(("location", "ilike", self.location))
        return domain

    def get_form_action(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.display_name,
            "res_model": "asset.audit.cycle",
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }

    def _notification_recipient_emails(self):
        self.ensure_one()
        helper = self.env["assetflow.mail.helper"]
        return helper._collect_emails(
            self.auditor_ids,
            self.department_id.manager_id,
            self.env.user,
        )

    def _send_workflow_email(self, event_label):
        helper = self.env["assetflow.mail.helper"]
        for record in self:
            helper.send_workflow_email(
                record,
                "assetflow_management.mail_template_asset_audit_workflow",
                "assetflow_management.action_report_asset_audit_workflow",
                record._notification_recipient_emails(),
                event_label,
            )

    def _get_workflow_pdf_title(self):
        self.ensure_one()
        return "Audit Cycle Sheet"

    def _get_workflow_pdf_asset_name(self):
        self.ensure_one()
        if self.scope_type == "department":
            return self.department_id.display_name or "Department Scope"
        if self.scope_type == "location":
            return self.location or "Location Scope"
        return "All Assets"

    def _get_workflow_pdf_status_label(self):
        self.ensure_one()
        return dict(self._fields["state"].selection).get(self.state, self.state)

    def _get_workflow_pdf_department_name(self):
        self.ensure_one()
        return self.department_id.display_name or "-"

    def _get_workflow_pdf_contact_name(self):
        self.ensure_one()
        return ", ".join(self.auditor_ids.mapped("name")) or "-"

    def _get_workflow_pdf_summary(self):
        self.ensure_one()
        return "Audit cycle covers %s assets and currently has %s discrepancies." % (
            self.asset_count,
            self.discrepancy_count,
        )

    def _get_workflow_pdf_lines(self):
        self.ensure_one()
        return [
            ("Reference", self.name or "-"),
            ("Scope", dict(self._fields["scope_type"].selection).get(self.scope_type, self.scope_type)),
            ("Department", self.department_id.display_name or "-"),
            ("Location", self.location or "-"),
            ("Start Date", str(self.start_date or "-")),
            ("End Date", str(self.end_date or "-")),
            ("Auditors", ", ".join(self.auditor_ids.mapped("name")) or "-"),
            ("Assets Covered", str(self.asset_count)),
            ("Discrepancies", str(self.discrepancy_count)),
        ]


class AssetAuditLine(models.Model):
    _name = "asset.audit.line"
    _description = "Asset Audit Line"
    _order = "asset_id"

    cycle_id = fields.Many2one("asset.audit.cycle", required=True, ondelete="cascade")
    asset_id = fields.Many2one("asset.asset", required=True)
    expected_location = fields.Char()
    actual_location = fields.Char()
    verification_status = fields.Selection(
        [("verified", "Verified"), ("missing", "Missing"), ("damaged", "Damaged")],
        default="verified",
    )
    notes = fields.Text()

    _sql_constraints = [
        ("asset_audit_line_cycle_asset_uniq", "unique(cycle_id, asset_id)", "An asset can appear only once in an audit cycle."),
    ]


class AssetFlowDashboard(models.TransientModel):
    _name = "assetflow.dashboard"
    _description = "AssetFlow Dashboard"

    available_asset_count = fields.Integer(compute="_compute_counts")
    allocated_asset_count = fields.Integer(compute="_compute_counts")
    maintenance_asset_count = fields.Integer(compute="_compute_counts")
    active_booking_count = fields.Integer(compute="_compute_counts")
    pending_transfer_count = fields.Integer(compute="_compute_counts")
    overdue_return_count = fields.Integer(compute="_compute_counts")
    asset_total_count = fields.Integer(compute="_compute_counts")

    def _asset_domain(self):
        user = self.env.user
        if user.has_group("base.group_system") or user.has_group("assetflow_management.group_assetflow_admin"):
            return []
        domain = []
        if user.assetflow_department_ids:
            domain = ["|", ("department_id", "in", user.assetflow_department_ids.ids), ("current_holder_id.user_id", "=", user.id)]
        elif user.has_group("assetflow_management.group_assetflow_employee"):
            domain = [("current_holder_id.user_id", "=", user.id)]
        return domain

    def _compute_counts(self):
        asset_model = self.env["asset.asset"]
        allocation_model = self.env["asset.asset.allocation"]
        booking_model = self.env["asset.asset.booking"]
        user_domain = self._asset_domain()
        asset_ids = asset_model.search(user_domain).ids if user_domain else asset_model.search([]).ids
        allocation_domain = [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)]
        booking_domain = [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)]
        for record in self:
            record.asset_total_count = len(asset_ids)
            record.available_asset_count = asset_model.search_count([("id", "in", asset_ids), ("lifecycle_state", "=", "available")])
            record.allocated_asset_count = asset_model.search_count([("id", "in", asset_ids), ("lifecycle_state", "=", "allocated")])
            record.maintenance_asset_count = asset_model.search_count([("id", "in", asset_ids), ("lifecycle_state", "=", "maintenance")])
            record.active_booking_count = booking_model.search_count(booking_domain + [("state", "in", ("confirmed", "ongoing"))])
            record.pending_transfer_count = allocation_model.search_count(allocation_domain + [("request_type", "=", "transfer"), ("state", "=", "requested")])
            record.overdue_return_count = allocation_model.search_count(allocation_domain + [("is_overdue", "=", True)])

    def action_open_assets(self):
        return self.env.ref("assetflow_management.action_asset_assets").sudo().read()[0]

    def action_open_allocations(self):
        return self.env.ref("assetflow_management.action_asset_allocations").sudo().read()[0]

    def action_open_bookings(self):
        return self.env.ref("assetflow_management.action_asset_bookings").sudo().read()[0]

    def action_open_maintenance(self):
        return self.env.ref("assetflow_management.action_asset_maintenance").sudo().read()[0]

    def action_open_logs(self):
        return self.env.ref("assetflow_management.action_asset_activity_logs").sudo().read()[0]

    @api.model
    def get_dashboard_payload(self):
        asset_model = self.env["asset.asset"]
        allocation_model = self.env["asset.asset.allocation"]
        booking_model = self.env["asset.asset.booking"]
        maintenance_model = self.env["asset.maintenance.request"]
        audit_model = self.env["asset.audit.cycle"]
        log_model = self.env["asset.activity.log"]

        asset_domain = self._asset_domain()
        assets = asset_model.search(asset_domain, order="id desc")
        asset_ids = assets.ids
        allocation_domain = [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)]
        booking_domain = [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)]
        maintenance_domain = [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)]
        audit_domain = ["|", ("department_id", "in", self.env.user.assetflow_department_ids.ids), ("auditor_ids.user_id", "=", self.env.user.id)]
        if self.env.user.has_group("base.group_system") or self.env.user.has_group("assetflow_management.group_assetflow_admin") or self.env.user.has_group("assetflow_management.group_assetflow_manager"):
            audit_domain = []

        lifecycle_counts = {
            row["lifecycle_state"]: row["lifecycle_state_count"]
            for row in asset_model.read_group(
                [("id", "in", asset_ids)] if asset_ids else [("id", "=", 0)],
                ["lifecycle_state"],
                ["lifecycle_state"],
            )
        }
        category_rows = asset_model.read_group(
            [("id", "in", asset_ids)] if asset_ids else [("id", "=", 0)],
            ["category_id"],
            ["category_id"],
            limit=6,
            orderby="category_id_count desc",
        )
        department_rows = asset_model.read_group(
            [("id", "in", asset_ids)] if asset_ids else [("id", "=", 0)],
            ["department_id"],
            ["department_id"],
            limit=6,
            orderby="department_id_count desc",
        )
        maintenance_rows = maintenance_model.read_group(
            maintenance_domain,
            ["state"],
            ["state"],
        )
        logs = log_model.search_read(
            [("asset_id", "in", asset_ids)] if asset_ids else [("id", "=", 0)],
            ["name", "activity_type", "severity", "activity_datetime", "asset_id"],
            limit=8,
            order="activity_datetime desc, id desc",
        )
        overdue_returns = allocation_model.search_read(
            allocation_domain + [("is_overdue", "=", True)],
            ["name", "asset_id", "employee_id", "expected_return_date"],
            limit=6,
            order="expected_return_date asc, id desc",
        )
        upcoming_bookings = booking_model.search_read(
            booking_domain + [("state", "in", ("confirmed", "ongoing"))],
            ["name", "asset_id", "employee_id", "start_datetime", "end_datetime", "state"],
            limit=6,
            order="start_datetime asc, id asc",
        )
        open_maintenance = maintenance_model.search_read(
            maintenance_domain + [("state", "not in", ("resolved", "rejected"))],
            ["name", "asset_id", "priority", "state", "technician_name"],
            limit=6,
            order="request_date desc, id desc",
        )
        audit_cycles = audit_model.search_read(
            audit_domain,
            ["name", "state", "start_date", "end_date", "discrepancy_count", "department_id"],
            limit=6,
            order="start_date desc, id desc",
        )

        total_assets = len(asset_ids)
        allocated_assets = lifecycle_counts.get("allocated", 0)
        available_assets = lifecycle_counts.get("available", 0)
        maintenance_assets = lifecycle_counts.get("maintenance", 0)
        booked_assets = lifecycle_counts.get("reserved", 0)
        utilization_pct = round(((allocated_assets + booked_assets) / total_assets) * 100, 2) if total_assets else 0.0

        return {
            "role_labels": self._get_role_labels(),
            "scope": {
                "departments": self.env.user.assetflow_department_ids.mapped("name"),
                "categories": self.env.user.assetflow_category_ids.mapped("name"),
            },
            "stats": {
                "total_assets": total_assets,
                "available_assets": available_assets,
                "allocated_assets": allocated_assets,
                "maintenance_assets": maintenance_assets,
                "booked_assets": booked_assets,
                "active_bookings": booking_model.search_count(booking_domain + [("state", "in", ("confirmed", "ongoing"))]),
                "pending_transfers": allocation_model.search_count(allocation_domain + [("request_type", "=", "transfer"), ("state", "=", "requested")]),
                "overdue_returns": allocation_model.search_count(allocation_domain + [("is_overdue", "=", True)]),
                "open_maintenance": maintenance_model.search_count(maintenance_domain + [("state", "not in", ("resolved", "rejected"))]),
                "audit_cycles": audit_model.search_count(audit_domain),
                "utilization_pct": utilization_pct,
            },
            "lifecycle_breakdown": [
                {"key": "available", "label": "Available", "count": available_assets},
                {"key": "allocated", "label": "Allocated", "count": allocated_assets},
                {"key": "reserved", "label": "Reserved", "count": booked_assets},
                {"key": "maintenance", "label": "Maintenance", "count": maintenance_assets},
                {"key": "retired", "label": "Retired", "count": lifecycle_counts.get("retired", 0)},
                {"key": "disposed", "label": "Disposed", "count": lifecycle_counts.get("disposed", 0)},
            ],
            "top_categories": [
                {
                    "name": row["category_id"][1] if row.get("category_id") else "Uncategorized",
                    "count": row["category_id_count"],
                }
                for row in category_rows
            ],
            "top_departments": [
                {
                    "name": row["department_id"][1] if row.get("department_id") else "Unassigned",
                    "count": row["department_id_count"],
                }
                for row in department_rows
            ],
            "maintenance_lane_counts": [
                {
                    "state": row["state"],
                    "count": row["state_count"],
                }
                for row in maintenance_rows
            ],
            "recent_logs": logs,
            "overdue_returns": overdue_returns,
            "upcoming_bookings": upcoming_bookings,
            "open_maintenance": open_maintenance,
            "audit_cycles": audit_cycles,
            "action_xmlids": {
                "assets": "assetflow_management.action_asset_assets",
                "allocations": "assetflow_management.action_asset_allocations",
                "bookings": "assetflow_management.action_asset_bookings",
                "maintenance": "assetflow_management.action_asset_maintenance",
                "audits": "assetflow_management.action_asset_audits",
                "logs": "assetflow_management.action_asset_activity_logs",
                "reports": "assetflow_management.action_asset_reports",
                "imports": "assetflow_management.action_asset_master_import",
                "asset_import": "assetflow_management.action_asset_import_assets",
            },
        }

    def _get_role_labels(self):
        user = self.env.user
        labels = []
        if user.has_group("base.group_system") or user.has_group("assetflow_management.group_assetflow_admin"):
            labels.append("Admin")
        if user.has_group("assetflow_management.group_assetflow_manager"):
            labels.append("Asset Manager")
        if user.has_group("assetflow_management.group_assetflow_department_head"):
            labels.append("Department Head")
        if not labels:
            labels.append("Employee")
        return labels

    @api.model
    def cron_flag_overdue_returns(self):
        overdue_allocations = self.env["asset.asset.allocation"].search([("is_overdue", "=", True)])
        for allocation in overdue_allocations:
            existing = self.env["asset.activity.log"].search_count(
                [
                    ("asset_id", "=", allocation.asset_id.id),
                    ("allocation_id", "=", allocation.id),
                    ("activity_type", "=", "alert"),
                    ("severity", "=", "critical"),
                ]
            )
            if not existing:
                allocation.asset_id._log_activity(
                    "alert",
                    "Overdue return flagged for %s" % allocation.asset_id.display_name,
                    allocation_id=allocation.id,
                    employee_id=allocation.employee_id.id or False,
                    severity="critical",
                )
        self.env["asset.asset.allocation"].cron_send_overdue_alerts()

    @api.model
    def cron_send_near_return_alerts(self):
        self.env["asset.asset.allocation"].cron_send_near_return_alerts()


class AssetFlowAnalyticsReport(models.TransientModel):
    _name = "assetflow.analytics.report"
    _description = "AssetFlow Reports and Analytics"

    date_from = fields.Date()
    date_to = fields.Date(default=lambda self: fields.Date.context_today(self))
    summary_html = fields.Html(compute="_compute_summary_html", sanitize=False)

    def _date_domain(self, field_name):
        self.ensure_one()
        domain = []
        if self.date_from:
            domain.append((field_name, ">=", self.date_from))
        if self.date_to:
            domain.append((field_name, "<=", self.date_to))
        return domain

    def _compute_summary_html(self):
        for record in self:
            asset_model = self.env["asset.asset"]
            allocation_model = self.env["asset.asset.allocation"]
            booking_model = self.env["asset.asset.booking"]
            maintenance_model = self.env["asset.maintenance.request"]
            total_assets = asset_model.search_count([])
            allocated = asset_model.search_count([("lifecycle_state", "=", "allocated")])
            overdue = allocation_model.search_count([("is_overdue", "=", True)])
            bookings = booking_model.search_count(record._date_domain("start_datetime"))
            maintenance = maintenance_model.search_count(record._date_domain("request_date"))
            record.summary_html = """
                <div class="o_group">
                    <div class="alert alert-info">
                        <strong>AssetFlow Analytics Pack</strong><br/>
                        Download includes Department Allocation, Most Used Assets, Maintenance Frequency,
                        Booking Heatmap, and Overdue Return List.
                    </div>
                    <div class="row">
                        <div class="col-3"><strong>Total Assets</strong><br/>%s</div>
                        <div class="col-3"><strong>Allocated</strong><br/>%s</div>
                        <div class="col-3"><strong>Bookings</strong><br/>%s</div>
                        <div class="col-3"><strong>Overdue Returns</strong><br/>%s</div>
                    </div>
                    <div class="mt-3"><strong>Maintenance Requests:</strong> %s</div>
                </div>
            """ % (total_assets, allocated, bookings, overdue, maintenance)

    def _style_header(self, sheet):
        fill = PatternFill("solid", fgColor="164F78")
        font = Font(color="FFFFFF", bold=True)
        for cell in sheet[1]:
            cell.fill = fill
            cell.font = font

    def _append_sheet(self, workbook, title, headers, rows):
        sheet = workbook.create_sheet(title=title)
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        self._style_header(sheet)
        for column_cells in sheet.columns:
            max_len = max(len(str(cell.value or "")) for cell in column_cells)
            sheet.column_dimensions[column_cells[0].column_letter].width = min(max(max_len + 2, 12), 42)
        return sheet

    def _department_allocation_rows(self):
        rows = []
        departments = self.env["hr.department"].search([], order="name")
        asset_model = self.env["asset.asset"]
        for department in departments:
            domain = [("department_id", "=", department.id)]
            rows.append(
                [
                    department.name,
                    asset_model.search_count(domain),
                    asset_model.search_count(domain + [("lifecycle_state", "=", "available")]),
                    asset_model.search_count(domain + [("lifecycle_state", "=", "allocated")]),
                    asset_model.search_count(domain + [("lifecycle_state", "=", "reserved")]),
                    asset_model.search_count(domain + [("lifecycle_state", "=", "maintenance")]),
                ]
            )
        unassigned_domain = [("department_id", "=", False)]
        rows.append(
            [
                "Unassigned",
                asset_model.search_count(unassigned_domain),
                asset_model.search_count(unassigned_domain + [("lifecycle_state", "=", "available")]),
                asset_model.search_count(unassigned_domain + [("lifecycle_state", "=", "allocated")]),
                asset_model.search_count(unassigned_domain + [("lifecycle_state", "=", "reserved")]),
                asset_model.search_count(unassigned_domain + [("lifecycle_state", "=", "maintenance")]),
            ]
        )
        return rows

    def _most_used_rows(self):
        asset_model = self.env["asset.asset"]
        allocation_model = self.env["asset.asset.allocation"]
        booking_model = self.env["asset.asset.booking"]
        rows = []
        for asset in asset_model.search([], order="asset_tag"):
            allocation_count = allocation_model.search_count([("asset_id", "=", asset.id), ("state", "in", ("approved", "active", "returned"))])
            booking_count = booking_model.search_count([("asset_id", "=", asset.id)] + self._date_domain("start_datetime"))
            total_usage = allocation_count + booking_count
            if total_usage:
                rows.append([asset.asset_tag, asset.name, asset.category_id.name or "", asset.department_id.name or "", allocation_count, booking_count, total_usage])
        return sorted(rows, key=lambda row: row[-1], reverse=True)

    def _maintenance_frequency_rows(self):
        rows = []
        maintenance_model = self.env["asset.maintenance.request"]
        assets = self.env["asset.asset"].search([], order="asset_tag")
        for asset in assets:
            domain = [("asset_id", "=", asset.id)] + self._date_domain("request_date")
            total = maintenance_model.search_count(domain)
            if total:
                rows.append(
                    [
                        asset.asset_tag,
                        asset.name,
                        total,
                        maintenance_model.search_count(domain + [("priority", "=", "critical")]),
                        maintenance_model.search_count(domain + [("state", "=", "resolved")]),
                        maintenance_model.search_count(domain + [("state", "not in", ("resolved", "rejected"))]),
                    ]
                )
        return sorted(rows, key=lambda row: row[2], reverse=True)

    def _booking_heatmap_rows(self):
        heatmap = {}
        bookings = self.env["asset.asset.booking"].search([("state", "!=", "cancelled")] + self._date_domain("start_datetime"))
        for booking in bookings:
            if not booking.start_datetime:
                continue
            local_dt = fields.Datetime.context_timestamp(self, booking.start_datetime)
            key = (local_dt.strftime("%A"), local_dt.hour)
            heatmap[key] = heatmap.get(key, 0) + 1
        return [[day, "%02d:00" % hour, count] for (day, hour), count in sorted(heatmap.items(), key=lambda item: (item[0][0], item[0][1]))]

    def _overdue_rows(self):
        rows = []
        for allocation in self.env["asset.asset.allocation"].search([("is_overdue", "=", True)], order="expected_return_date asc"):
            rows.append(
                [
                    allocation.name,
                    allocation.asset_id.asset_tag,
                    allocation.asset_id.name,
                    allocation.employee_id.name or "",
                    allocation.department_id.name or "",
                    str(allocation.expected_return_date or ""),
                    allocation.asset_id.location or "",
                    dict(allocation._fields["state"].selection).get(allocation.state, allocation.state),
                ]
            )
        return rows

    def action_export_xlsx(self):
        self.ensure_one()
        workbook = Workbook()
        workbook.remove(workbook.active)
        self._append_sheet(
            workbook,
            "Department Allocation",
            ["Department", "Total Assets", "Available", "Allocated", "Reserved", "Maintenance"],
            self._department_allocation_rows(),
        )
        self._append_sheet(
            workbook,
            "Most Used Assets",
            ["Asset Tag", "Asset", "Category", "Department", "Allocations", "Bookings", "Total Usage"],
            self._most_used_rows(),
        )
        self._append_sheet(
            workbook,
            "Maintenance Frequency",
            ["Asset Tag", "Asset", "Total Requests", "Critical", "Resolved", "Open"],
            self._maintenance_frequency_rows(),
        )
        self._append_sheet(
            workbook,
            "Booking Heatmap",
            ["Day", "Hour", "Booking Count"],
            self._booking_heatmap_rows(),
        )
        self._append_sheet(
            workbook,
            "Overdue Returns",
            ["Request", "Asset Tag", "Asset", "Employee", "Department", "Expected Return", "Location", "Status"],
            self._overdue_rows(),
        )
        stream = BytesIO()
        workbook.save(stream)
        attachment = self.env["ir.attachment"].sudo().create(
            {
                "name": "AssetFlow_Analytics_Report.xlsx",
                "type": "binary",
                "datas": base64.b64encode(stream.getvalue()),
                "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }


class AssetActivityLog(models.Model):
    _name = "asset.activity.log"
    _description = "Asset Activity Log"
    _order = "activity_datetime desc, id desc"

    name = fields.Char(required=True)
    activity_type = fields.Selection(
        [
            ("allocation", "Allocation"),
            ("return", "Return"),
            ("booking", "Booking"),
            ("maintenance", "Maintenance"),
            ("audit", "Audit"),
            ("alert", "Alert"),
        ],
        required=True,
        default="alert",
    )
    severity = fields.Selection(
        [("info", "Info"), ("warning", "Warning"), ("critical", "Critical")],
        default="info",
    )
    activity_datetime = fields.Datetime(default=fields.Datetime.now, required=True)
    asset_id = fields.Many2one("asset.asset", ondelete="cascade")
    allocation_id = fields.Many2one("asset.asset.allocation", ondelete="set null")
    employee_id = fields.Many2one("hr.employee", string="Related Employee")
    department_id = fields.Many2one("hr.department")
    performed_by_id = fields.Many2one("hr.employee", string="Performed By")
    details = fields.Text()
