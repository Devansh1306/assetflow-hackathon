/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

function many2oneName(value) {
    return Array.isArray(value) ? value[1] : (value || "");
}

function formatDateTime(value) {
    if (!value) {
        return "";
    }
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
        return value;
    }
    return date.toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
    });
}

export class AssetFlowDashboard extends Component {
    static template = "assetflow_management.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            loading: true,
            activeTab: "overview",
            payload: {
                role_labels: [],
                scope: { departments: [], categories: [] },
                stats: {},
                lifecycle_breakdown: [],
                top_categories: [],
                top_departments: [],
                maintenance_lane_counts: [],
                recent_logs: [],
                overdue_returns: [],
                upcoming_bookings: [],
                open_maintenance: [],
                audit_cycles: [],
                action_xmlids: {},
            },
        });

        onWillStart(async () => {
            await this.loadDashboard();
        });
    }

    async loadDashboard() {
        this.state.loading = true;
        this.state.payload = await this.orm.call("assetflow.dashboard", "get_dashboard_payload", []);
        this.state.loading = false;
    }

    setTab(tab) {
        this.state.activeTab = tab;
    }

    async openAction(key) {
        const xmlid = this.state.payload.action_xmlids[key];
        if (xmlid) {
            await this.action.doAction(xmlid);
        }
    }

    get stats() {
        return this.state.payload.stats || {};
    }

    get overviewCards() {
        return [
            {
                key: "total_assets",
                label: "Registered Assets",
                value: this.stats.total_assets || 0,
                tone: "slate",
                icon: "fa fa-cubes",
            },
            {
                key: "available_assets",
                label: "Available",
                value: this.stats.available_assets || 0,
                tone: "green",
                icon: "fa fa-check-circle",
            },
            {
                key: "allocated_assets",
                label: "Allocated",
                value: this.stats.allocated_assets || 0,
                tone: "blue",
                icon: "fa fa-user-circle",
            },
            {
                key: "maintenance_assets",
                label: "Under Maintenance",
                value: this.stats.maintenance_assets || 0,
                tone: "amber",
                icon: "fa fa-wrench",
            },
            {
                key: "active_bookings",
                label: "Active Bookings",
                value: this.stats.active_bookings || 0,
                tone: "rose",
                icon: "fa fa-calendar",
            },
            {
                key: "pending_transfers",
                label: "Pending Transfers",
                value: this.stats.pending_transfers || 0,
                tone: "violet",
                icon: "fa fa-random",
            },
        ];
    }

    get scopeBadges() {
        const badges = [];
        for (const role of this.state.payload.role_labels || []) {
            badges.push({ type: "role", label: role });
        }
        for (const dept of this.state.payload.scope.departments || []) {
            badges.push({ type: "dept", label: dept });
        }
        for (const category of this.state.payload.scope.categories || []) {
            badges.push({ type: "category", label: category });
        }
        return badges;
    }

    lifecycleWidth(count) {
        const total = this.stats.total_assets || 0;
        return total ? Math.max(6, Math.round((count / total) * 100)) : 0;
    }

    many2oneName(value) {
        return many2oneName(value);
    }

    formatDateTime(value) {
        return formatDateTime(value);
    }
}

registry.category("actions").add("assetflow_management.dashboard", AssetFlowDashboard);
