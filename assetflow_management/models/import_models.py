import base64
import io
import re

import openpyxl

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AssetMasterImport(models.Model):
    _name = "asset.master.import"
    _description = "AssetFlow Master Import"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(compute="_compute_name", store=True)
    import_type = fields.Selection(
        [
            ("department", "Departments"),
            ("category", "Categories"),
            ("employee", "Employees & Roles"),
            ("asset", "Assets"),
        ],
        required=True,
        default="department",
        tracking=True,
    )
    file = fields.Binary(string="Upload Excel File", required=True)
    file_name = fields.Char()
    state = fields.Selection(
        [("draft", "Draft"), ("imported", "Imported"), ("failed", "Failed")],
        default="draft",
        required=True,
        tracking=True,
    )
    log = fields.Text(readonly=True)

    def action_download_template(self):
        self.ensure_one()
        template_map = {
            "department": "assetflow_departments_template.csv",
            "category": "assetflow_categories_template.csv",
            "employee": "assetflow_employees_template.csv",
            "asset": "assetflow_assets_template.csv",
        }
        filename = template_map.get(self.import_type, "assetflow_departments_template.csv")
        return {
            "type": "ir.actions.act_url",
            "url": "/assetflow_management/static/src/templates/%s" % filename,
            "target": "self",
        }

    @api.depends("import_type")
    def _compute_name(self):
        labels = dict(self._fields["import_type"].selection)
        for record in self:
            record.name = "Import %s" % labels.get(record.import_type, "Masters")

    @api.model
    def _normalize_header(self, value):
        return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())

    def _load_sheet(self):
        self.ensure_one()
        if not self.file:
            raise ValidationError("Please upload an Excel file first.")
        try:
            workbook = openpyxl.load_workbook(
                io.BytesIO(base64.b64decode(self.file)), data_only=True
            )
            return workbook.active
        except Exception as exc:
            raise ValidationError("Failed to read the Excel file: %s" % exc) from exc

    @api.model
    def _slug_code(self, value, fallback="CAT"):
        normalized = re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())
        return (normalized[:8] or fallback).upper()

    @api.model
    def _normalize_department_name(self, institute_name, department_name):
        institute = str(institute_name or "").strip()
        department = str(department_name or "").strip()
        if not department:
            return "", ""
        if institute and institute.lower() not in department.lower():
            return "%s - %s" % (institute, department), institute
        return department, institute

    def _get_or_create_category(self, Category, category_name, code_hint=None, warranty_months=None):
        category_name = str(category_name or "").strip()
        if not category_name:
            return False, False
        search_domain = [("name", "=ilike", category_name)]
        category = Category.search(search_domain, limit=1)
        created = False
        if not category and code_hint:
            category = Category.search([("code", "=ilike", code_hint)], limit=1)
        if not category:
            base_code = self._slug_code(code_hint or category_name)
            code = base_code
            suffix = 2
            while Category.search_count([("code", "=", code)]):
                code = "%s%s" % (base_code[:6], suffix)
                suffix += 1
            vals = {"name": category_name, "code": code}
            if warranty_months not in (None, ""):
                vals["warranty_months"] = int(float(warranty_months))
            category = Category.create(vals)
            created = True
        return category, created

    def _get_or_create_department(self, Department, department_name, institute_name=None):
        department_name = str(department_name or "").strip()
        if not department_name:
            return False, False
        normalized_name, institute_label = self._normalize_department_name(institute_name, department_name)
        department = Department.search([("name", "=ilike", normalized_name)], limit=1)
        created = False
        if not department:
            vals = {"name": normalized_name}
            if institute_label and normalized_name != institute_label:
                parent = Department.search([("name", "=ilike", institute_label)], limit=1)
                if not parent:
                    parent = Department.create({"name": institute_label})
                vals["parent_id"] = parent.id
            department = Department.create(vals)
            created = True
        return department, created

    def action_import(self):
        self.ensure_one()
        sheet = self._load_sheet()
        if self.import_type == "department":
            summary, log_lines = self._import_departments(sheet)
        elif self.import_type == "category":
            summary, log_lines = self._import_categories(sheet)
        elif self.import_type == "asset":
            summary, log_lines = self._import_assets(sheet)
        else:
            summary, log_lines = self._import_employees(sheet)

        self.write(
            {
                "state": "imported",
                "log": "\n".join([summary, "========================================"] + log_lines),
            }
        )
        self.message_post(body=summary.replace("\n", "<br/>"))

    def _sheet_headers(self, sheet):
        header_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), [])
        headers = [self._normalize_header(value) for value in header_row]

        def col_index(*names, fallback=None):
            normalized = [self._normalize_header(name) for name in names]
            for idx, header in enumerate(headers):
                if header in normalized:
                    return idx
            return fallback

        return col_index

    def _import_departments(self, sheet):
        col = self._sheet_headers(sheet)
        name_col = col("Department", "Department Name", fallback=0)
        parent_col = col("Parent Department", "Parent")
        manager_email_col = col("Manager Email", "Head Email")
        active_col = col("Active", "Status")
        created = updated = skipped = 0
        logs = []
        Department = self.env["hr.department"].sudo()
        Users = self.env["res.users"].sudo()

        for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            dept_name = str(row[name_col]).strip() if len(row) > name_col and row[name_col] else ""
            if not dept_name:
                skipped += 1
                logs.append("Row %s: Skipped due to missing department name." % row_idx)
                continue

            vals = {}
            if parent_col is not None and len(row) > parent_col and row[parent_col]:
                parent = Department.search([("name", "=ilike", str(row[parent_col]).strip())], limit=1)
                if parent:
                    vals["parent_id"] = parent.id
            if manager_email_col is not None and len(row) > manager_email_col and row[manager_email_col]:
                user = Users.search([("login", "=ilike", str(row[manager_email_col]).strip())], limit=1)
                if user and user.partner_id:
                    vals["manager_id"] = user.partner_id.id
            if active_col is not None and len(row) > active_col:
                raw = str(row[active_col] or "").strip().lower()
                if raw:
                    vals["active"] = raw in ("1", "true", "yes", "active")

            department = Department.search([("name", "=ilike", dept_name)], limit=1)
            if department:
                department.write(vals)
                updated += 1
                logs.append("Row %s: Updated department '%s'." % (row_idx, dept_name))
            else:
                vals["name"] = dept_name
                Department.create(vals)
                created += 1
                logs.append("Row %s: Created department '%s'." % (row_idx, dept_name))

        summary = "Department import complete:\n- Created %s\n- Updated %s\n- Skipped %s" % (created, updated, skipped)
        return summary, logs

    def _import_categories(self, sheet):
        col = self._sheet_headers(sheet)
        name_col = col("Category", "Category Name", fallback=0)
        code_col = col("Code", "Category Code", fallback=1)
        warranty_col = col("Warranty", "Warranty Months")
        manager_email_col = col("Manager Email")
        head_email_col = col("Department Head Email", "Head Email")
        created = updated = skipped = 0
        logs = []
        Category = self.env["asset.asset.category"].sudo()
        Users = self.env["res.users"].sudo()

        for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            name = str(row[name_col]).strip() if len(row) > name_col and row[name_col] else ""
            code = str(row[code_col]).strip() if len(row) > code_col and row[code_col] else ""
            if not name or not code:
                skipped += 1
                logs.append("Row %s: Skipped due to missing category name/code." % row_idx)
                continue

            vals = {"name": name, "code": code}
            if warranty_col is not None and len(row) > warranty_col and row[warranty_col] not in (None, ""):
                vals["warranty_months"] = int(float(row[warranty_col]))
            if manager_email_col is not None and len(row) > manager_email_col and row[manager_email_col]:
                user = Users.search([("login", "=ilike", str(row[manager_email_col]).strip())], limit=1)
                if user:
                    vals["manager_user_id"] = user.id
            if head_email_col is not None and len(row) > head_email_col and row[head_email_col]:
                user = Users.search([("login", "=ilike", str(row[head_email_col]).strip())], limit=1)
                if user:
                    vals["department_head_user_id"] = user.id

            category = Category.search(["|", ("name", "=ilike", name), ("code", "=ilike", code)], limit=1)
            if category:
                category.write(vals)
                updated += 1
                logs.append("Row %s: Updated category '%s'." % (row_idx, name))
            else:
                Category.create(vals)
                created += 1
                logs.append("Row %s: Created category '%s'." % (row_idx, name))

        summary = "Category import complete:\n- Created %s\n- Updated %s\n- Skipped %s" % (created, updated, skipped)
        return summary, logs

    def _import_employees(self, sheet):
        col = self._sheet_headers(sheet)
        name_col = col("Name", "Employee Name", fallback=0)
        email_col = col("Email", "Login", fallback=1)
        dept_col = col("Department", fallback=2)
        roles_col = col("Roles", "Role")
        categories_col = col("Categories", "Category")
        created = updated = skipped = 0
        logs = []
        Employee = self.env["hr.employee"].sudo()
        Users = self.env["res.users"].sudo()
        Department = self.env["hr.department"].sudo()
        Category = self.env["asset.asset.category"].sudo()

        for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            name = str(row[name_col]).strip() if len(row) > name_col and row[name_col] else ""
            email = str(row[email_col]).strip() if len(row) > email_col and row[email_col] else ""
            if not name or not email:
                skipped += 1
                logs.append("Row %s: Skipped due to missing employee name/email." % row_idx)
                continue

            user = Users.search([("login", "=ilike", email)], limit=1)
            if not user:
                skipped += 1
                logs.append("Row %s: User '%s' not found, skipped role mapping." % (row_idx, email))
                continue

            employee = Employee.search([("user_id", "=", user.id)], limit=1)
            vals = {"name": name, "work_email": email, "user_id": user.id}
            if dept_col is not None and len(row) > dept_col and row[dept_col]:
                department = Department.search([("name", "=ilike", str(row[dept_col]).strip())], limit=1)
                if department:
                    vals["department_id"] = department.id
            if employee:
                employee.write(vals)
                updated += 1
            else:
                employee = Employee.create(vals)
                created += 1

            role_tokens = []
            if roles_col is not None and len(row) > roles_col and row[roles_col]:
                role_tokens = [token.strip().lower() for token in str(row[roles_col]).split(",") if token.strip()]

            role_vals = {}
            if "admin" in role_tokens:
                role_vals["assetflow_admin_role"] = True
            if "asset manager" in role_tokens or "manager" in role_tokens:
                role_vals["assetflow_manager_role"] = True
            if "department head" in role_tokens or "head" in role_tokens:
                role_vals["assetflow_department_head_role"] = True
            if employee.department_id:
                role_vals.setdefault("assetflow_department_ids", [(4, employee.department_id.id)])

            if categories_col is not None and len(row) > categories_col and row[categories_col]:
                category_ids = []
                for token in [token.strip() for token in str(row[categories_col]).split(",") if token.strip()]:
                    category = Category.search([("name", "=ilike", token)], limit=1)
                    if category:
                        category_ids.append(category.id)
                if category_ids:
                    role_vals["assetflow_category_ids"] = [(6, 0, category_ids)]

            if role_vals:
                user.write(role_vals)

            logs.append("Row %s: Synced employee '%s' and AssetFlow roles." % (row_idx, name))

        summary = "Employee import complete:\n- Created %s\n- Updated %s\n- Skipped %s" % (created, updated, skipped)
        return summary, logs

    def _import_assets(self, sheet):
        col = self._sheet_headers(sheet)
        name_col = col("Asset Name", "Name", fallback=0)
        tag_col = col("Asset Tag", "Tag")
        serial_col = col("Serial Number", "Serial")
        institute_col = col("Institute Name", "Institute")
        category_col = col("Category", fallback=1)
        category_code_col = col("Code", "Category Code")
        warranty_col = col("Warranty", "Warranty Months")
        department_col = col("Department", fallback=2)
        location_col = col("Location", fallback=3)
        condition_col = col("Condition", fallback=4)
        bookable_col = col("Bookable", "Shared", "Shared/Bookable")
        acquisition_cost_col = col("Acquisition Cost", "Cost")
        created = updated = skipped = categories_created = departments_created = 0
        logs = []

        Asset = self.env["asset.asset"].sudo()
        Category = self.env["asset.asset.category"].sudo()
        Department = self.env["hr.department"].sudo()

        for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            name = str(row[name_col]).strip() if len(row) > name_col and row[name_col] else ""
            category_name = str(row[category_col]).strip() if len(row) > category_col and row[category_col] else ""
            institute_name = str(row[institute_col]).strip() if institute_col is not None and len(row) > institute_col and row[institute_col] else ""
            if not name or not category_name:
                skipped += 1
                logs.append("Row %s: Skipped due to missing asset name/category." % row_idx)
                continue

            category_code = str(row[category_code_col]).strip() if category_code_col is not None and len(row) > category_code_col and row[category_code_col] else ""
            warranty_months = row[warranty_col] if warranty_col is not None and len(row) > warranty_col else None
            category, category_created = self._get_or_create_category(
                Category,
                category_name,
                code_hint=category_code,
                warranty_months=warranty_months,
            )
            if category_created:
                categories_created += 1
                logs.append("Row %s: Auto-created category '%s'." % (row_idx, category_name))

            tag = str(row[tag_col]).strip() if tag_col is not None and len(row) > tag_col and row[tag_col] else ""
            serial = str(row[serial_col]).strip() if serial_col is not None and len(row) > serial_col and row[serial_col] else ""
            department = False
            if department_col is not None and len(row) > department_col and row[department_col]:
                department, department_created = self._get_or_create_department(
                    Department,
                    row[department_col],
                    institute_name=institute_name,
                )
                if department_created:
                    departments_created += 1
                    logs.append(
                        "Row %s: Auto-created department '%s'."
                        % (row_idx, department.display_name)
                    )

            vals = {
                "name": name,
                "category_id": category.id,
                "serial_number": serial or False,
                "department_id": department.id if department else False,
                "location": str(row[location_col]).strip() if location_col is not None and len(row) > location_col and row[location_col] else False,
            }

            if condition_col is not None and len(row) > condition_col and row[condition_col]:
                raw_condition = str(row[condition_col]).strip().lower()
                condition_map = {
                    "new": "new",
                    "good": "good",
                    "fair": "fair",
                    "damaged": "damaged",
                }
                vals["condition_state"] = condition_map.get(raw_condition, "good")

            if bookable_col is not None and len(row) > bookable_col:
                raw_bookable = str(row[bookable_col] or "").strip().lower()
                if raw_bookable:
                    vals["is_bookable"] = raw_bookable in ("1", "true", "yes", "y", "bookable", "shared")

            if acquisition_cost_col is not None and len(row) > acquisition_cost_col and row[acquisition_cost_col] not in (None, ""):
                try:
                    vals["acquisition_cost"] = float(row[acquisition_cost_col])
                except (TypeError, ValueError):
                    vals["acquisition_cost"] = 0.0

            asset = False
            if tag:
                asset = Asset.search([("asset_tag", "=ilike", tag)], limit=1)
            if not asset and serial:
                asset = Asset.search([("serial_number", "=ilike", serial)], limit=1)
            if not asset:
                asset = Asset.search([("name", "=ilike", name), ("category_id", "=", category.id)], limit=1)

            if asset:
                asset.write(vals)
                updated += 1
                logs.append("Row %s: Updated asset '%s'." % (row_idx, name))
            else:
                if tag:
                    vals["asset_tag"] = tag
                Asset.create(vals)
                created += 1
                logs.append("Row %s: Created asset '%s'." % (row_idx, name))

        summary = (
            "Asset import complete:\n- Created %s\n- Updated %s\n- Auto-created categories %s\n"
            "- Auto-created departments %s\n- Skipped %s"
        ) % (created, updated, categories_created, departments_created, skipped)
        return summary, logs
