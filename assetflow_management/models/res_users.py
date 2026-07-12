from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    assetflow_department_ids = fields.Many2many(
        "hr.department",
        "assetflow_user_department_rel",
        "user_id",
        "department_id",
        string="AssetFlow Departments",
        help="Departments this user can manage or head inside AssetFlow.",
    )
    assetflow_category_ids = fields.Many2many(
        "asset.asset.category",
        "assetflow_user_category_rel",
        "user_id",
        "category_id",
        string="AssetFlow Categories",
        help="Categories this user can manage inside AssetFlow.",
    )

    assetflow_admin_role = fields.Boolean(
        string="AssetFlow Admin",
        compute="_compute_assetflow_roles",
        inverse="_inverse_assetflow_admin_role",
    )
    assetflow_manager_role = fields.Boolean(
        string="Asset Manager",
        compute="_compute_assetflow_roles",
        inverse="_inverse_assetflow_manager_role",
    )
    assetflow_department_head_role = fields.Boolean(
        string="Department Head",
        compute="_compute_assetflow_roles",
        inverse="_inverse_assetflow_department_head_role",
    )

    def _compute_assetflow_roles(self):
        admin_group = self.env.ref("assetflow_management.group_assetflow_admin", raise_if_not_found=False)
        manager_group = self.env.ref("assetflow_management.group_assetflow_manager", raise_if_not_found=False)
        department_head_group = self.env.ref("assetflow_management.group_assetflow_department_head", raise_if_not_found=False)
        for user in self:
            user.assetflow_admin_role = bool(admin_group and admin_group in user.group_ids)
            user.assetflow_manager_role = bool(manager_group and manager_group in user.group_ids)
            user.assetflow_department_head_role = bool(department_head_group and department_head_group in user.group_ids)

    def _inverse_assetflow_admin_role(self):
        group = self.env.ref("assetflow_management.group_assetflow_admin", raise_if_not_found=False)
        self._set_assetflow_group(group, "assetflow_admin_role")

    def _inverse_assetflow_manager_role(self):
        group = self.env.ref("assetflow_management.group_assetflow_manager", raise_if_not_found=False)
        self._set_assetflow_group(group, "assetflow_manager_role")

    def _inverse_assetflow_department_head_role(self):
        group = self.env.ref("assetflow_management.group_assetflow_department_head", raise_if_not_found=False)
        self._set_assetflow_group(group, "assetflow_department_head_role")

    def _set_assetflow_group(self, group, field_name):
        if not group:
            return
        for user in self:
            if user[field_name]:
                user.write({"group_ids": [(4, group.id)]})
            else:
                user.write({"group_ids": [(3, group.id)]})
