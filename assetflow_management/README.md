# AssetFlow Management

AssetFlow Management is an Odoo 19 module for university asset operations. It covers asset registration, Excel imports, allocation and transfer approvals, shared resource bookings, maintenance workflows, audit cycles, QR labels, scan desk operations, email notifications, PDF workflow reports, and analytics export.

Author: Devansh Shah

## Highlights

- Custom AssetFlow dashboard for live operations.
- Excel import for departments, categories, employees, and asset master data.
- Asset import auto-creates missing departments and categories.
- Allocation, transfer, return, booking, maintenance, and audit workflows.
- QR generation, label printing, and scan desk.
- Role-based access for Admin, Asset Manager, Department Head, and Employee.
- Workflow emails with PDF attachments.
- Reports and Analytics Excel download with department allocation, most used assets, maintenance frequency, booking heatmap, and overdue return list.

## Dependencies

Odoo apps:

- `base`
- `mail`
- `hr`
- `web`

Python:

- `openpyxl`

## Installation

1. Copy this `assetflow_management` folder into the Odoo addons path.
2. Install `openpyxl` if required.
3. Restart Odoo.
4. Update Apps List.
5. Install or upgrade `AssetFlow Management`.

## Demo Flow

1. Assign AssetFlow roles from the user form.
2. Import departments, categories, employees, and assets.
3. Register or review assets and print QR labels.
4. Submit an allocation request and approve it.
5. Book a shared asset and complete the booking.
6. Raise maintenance, assign technician email, start work, and resolve.
7. Create an audit cycle, generate audit lines, mark discrepancies, and close.
8. Export Reports and Analytics.
