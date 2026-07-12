# AssetFlow Management for Odoo 19

AssetFlow Management is an Odoo 19 application for tracking university assets from registration to allocation, transfer, booking, maintenance, audit, and reporting. It was built for the Ganpat University AssetFlow hackathon workflow and focuses on practical operations instead of static screens.

Author: Devansh Shah

## What AssetFlow Solves

Universities manage laptops, projectors, furniture, lab equipment, rooms, and shared resources across departments. AssetFlow gives administrators and department teams a single Odoo module to register assets, import master data, allocate assets, avoid double allocation, book shared resources, run maintenance workflows, perform audits, scan QR labels, and export analytics.

## Core Features

- Asset master directory with category, department, location, condition, lifecycle state, serial number, and QR code.
- Excel import for departments, categories, employees, roles, and assets.
- Asset import can auto-create missing departments and categories from uploaded asset sheets.
- Allocation, transfer, and return workflow with approval control and audit history.
- Shared resource booking with conflict prevention.
- Maintenance workflow from request approval to technician assignment, work start, and resolution.
- Audit cycle workflow with generated audit lines, discrepancy marking, and lifecycle updates for missing or damaged assets.
- QR label printing and scan desk for opening assets, allocation, return, and audit flow.
- Custom AssetFlow dashboard with cards, operational lists, role scope, and quick actions.
- Reports and analytics export in Excel format.
- Workflow emails with PDF attachments for allocations, bookings, maintenance, audits, reminders, and overdue alerts.

## Odoo Dependencies

The module depends on:

- `base`
- `mail`
- `hr`
- `web`

Python dependency:

- `openpyxl`

## Roles

AssetFlow uses its own security groups so it does not affect unrelated Inventory or souvenir shop access rules.

- `AssetFlow Admin`: full module access, configuration, imports, reports, and all workflow actions.
- `Asset Manager`: operational access for assets, approvals, maintenance, bookings, imports, and reporting.
- `Department Head`: scoped approval and visibility for assigned departments or asset categories.
- `Employee`: limited create/read access for requests and bookings.

User role assignment is available from the Odoo user form with AssetFlow role toggles and department/category scope fields.

## Main Workflow

1. Configure roles for administrators, asset managers, and department heads.
2. Import or create departments, categories, employees, and asset master records.
3. Register assets with location, department, category, serial number, condition, and bookable flag.
4. Print QR labels for physical assets.
5. Allocate assets to employees or departments through approval workflow.
6. Use transfer requests when an already allocated asset needs to move to another holder.
7. Raise return requests and mark returned assets with condition check-in.
8. Book shared assets such as projectors, rooms, and equipment with time conflict validation.
9. Raise maintenance requests, assign technicians, start work, and resolve.
10. Create audit cycles, generate audit lines, verify assets, and close with discrepancy handling.
11. Review dashboard, activity logs, overdue returns, maintenance lanes, audit cycles, and analytics exports.

## Excel Imports

Import screens are available from AssetFlow configuration and from the asset list import button.

Supported import types:

- Departments
- Categories
- Employees and role mappings
- Assets

Template files are included under:

```text
assetflow_management/static/src/templates/
```

The asset import supports institute and department mapping, and will create missing categories or departments where possible.

## QR and Scan Flow

Every asset generates a QR payload and QR image. From the asset form, users can print asset labels. The scan desk supports:

- Scan to open asset
- Scan to allocate
- Scan to return
- Scan to audit

This is designed for physical inventory checks and quick counter operations.

## Mail and PDF Notifications

AssetFlow sends workflow emails with branded PDF attachments for:

- Allocation submitted, approved, rejected, and returned
- Resource booking confirmed, started, completed, and cancelled
- Maintenance approved, rejected, technician assigned, work started, and resolved
- Audit cycle started and closed
- Near return reminders
- Overdue return alerts

Recipients are derived from workflow participants, department/category managers, technicians, auditors, current user, and record followers.

## Reports and Analytics

The Reports and Analytics screen exports an Excel workbook containing:

- Department-wise allocation report
- Most used assets
- Maintenance frequency
- Booking heatmap
- Overdue return list

This gives evaluators a single downloadable operational report instead of only graph/pivot views.

## Installation

1. Copy `assetflow_management` into the Odoo addons path.
2. Install Python dependency if not already available:

```bash
pip install openpyxl
```

3. Restart Odoo.
4. Update Apps List.
5. Install or upgrade `AssetFlow Management`.
6. Configure outgoing mail server if email delivery is required.

## Scheduled Actions

The module registers scheduled jobs for:

- Overdue return alerts
- Near return alerts

These jobs run daily and prevent duplicate reminder spam for the same day.

## Demo Checklist

- Create one department and one category, or import them via Excel.
- Create one normal asset and one bookable/shared asset.
- Print a QR label for one asset.
- Submit and approve an allocation request.
- Create a return request and mark it returned.
- Confirm and complete a booking.
- Approve a maintenance request, assign technician email, start work, and resolve.
- Create an audit cycle, generate assets, mark one discrepancy, and close.
- Download Reports and Analytics Excel.

## Repository Contents

This repository contains multiple Odoo custom modules. The hackathon module is:

```text
assetflow_management/
```

The generated distributable zip contains only the `assetflow_management` module folder.
