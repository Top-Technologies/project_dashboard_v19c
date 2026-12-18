/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { rpc } from "@web/core/network/rpc";
import { Component, useState, onWillStart } from "@odoo/owl";

export class TechnicalDashboardV19 extends Component {
    static template = "project_dashboard_v19c.TechnicalDashboardV19";

    setup() {
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            error: null,
            mode: "team",           // "team" | "individual"
            selectedUserId: null,
            selectedProjectId: null,
            dateFilter: "all",      // "all" | "week" | "month" | "quarter" | "year"
            riskSeverity: "all",    // "all" | "high" | "medium" | "low"
            ragFilter: "all",       // "all" | "green" | "amber" | "red"
            agingFilter: null,      // null | "1_3" | "4_7" | "8_plus"
            sdlcScope: "all",       // "all" | "main" | "sub"
            activeGovTab: "overdue",// "overdue" | "client_actions" | "risks" | "rework" | "cancelled"
            govPage: 1,
            govPageSize: 10,
            projectSearch: "",
            projectStatusFilter: "all",
            projectSortBy: "total_tasks",
            projectSortDir: "desc",
            govSearch: "",
            data: null,
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData() {
        this.state.loading = true;
        this.state.error = null;
        try {
            const result = await rpc("/project_dashboard_v19c/performance_hub_data", {
                mode: this.state.mode,
                user_id: this.state.selectedUserId,
                date_filter: this.state.dateFilter,
                project_id: this.state.selectedProjectId,
                risk_severity: this.state.riskSeverity,
            });
            this.state.data = result;
            if (this.state.mode === "individual" && !this.state.selectedUserId) {
                this.state.selectedUserId = result.selected_user_id;
            }
        } catch (err) {
            console.error("[TechnicalDashboard] Load error:", err);
            this.state.error = err?.data?.message || err?.message || "Failed to load Technical Dashboard data.";
        } finally {
            this.state.loading = false;
        }
    }

    async setMode(mode) {
        if (this.state.mode === mode) return;
        this.state.mode = mode;
        if (mode === "team") {
            this.state.selectedUserId = null;
        } else if (!this.state.selectedUserId && this.state.data?.current_user_id) {
            this.state.selectedUserId = this.state.data.current_user_id;
        }
        await this.loadData();
    }

    async drillIntoMember(userId) {
        this.state.mode = "individual";
        this.state.selectedUserId = Number(userId);
        await this.loadData();
    }

    async filterByProject(projectId) {
        const nextId = projectId ? Number(projectId) : null;
        this.state.selectedProjectId = this.state.selectedProjectId === nextId ? null : nextId;
        await this.loadData();
    }

    async onProjectSelectChange(ev) {
        this.state.selectedProjectId = ev.target.value ? Number(ev.target.value) : null;
        await this.loadData();
    }

    async onUserChange(ev) {
        this.state.selectedUserId = Number(ev.target.value);
        await this.loadData();
    }

    async onDateFilterChange(ev) {
        this.state.dateFilter = ev.target.value;
        await this.loadData();
    }

    async onRiskSeverityChange(ev) {
        this.state.riskSeverity = ev.target.value || "all";
        await this.loadData();
    }

    setRagFilter(key) {
        this.state.ragFilter = this.state.ragFilter === key ? "all" : key;
    }

    selectAgingBucket(bucketKey) {
        this.state.activeGovTab = "overdue";
        this.state.agingFilter = this.state.agingFilter === bucketKey ? null : bucketKey;
        this.state.govSearch = "";
        this.state.govPage = 1;
        const el = document.getElementById("tdash-governance-panel");
        if (el) {
            el.scrollIntoView({ behavior: "smooth", block: "start" });
        }
    }

    filterGovBySdlcPhase(phase) {
        this.state.activeGovTab = "overdue";
        this.state.agingFilter = null;
        this.state.govSearch = this.state.govSearch === phase.label ? "" : phase.label;
        this.state.govPage = 1;
        const el = document.getElementById("tdash-governance-panel");
        if (el) {
            el.scrollIntoView({ behavior: "smooth", block: "start" });
        }
    }

    openAttentionItem(item) {
        if (!item) return;
        if (item.kind === "risk") return this.openRiskForm(item.id);
        if (item.kind === "client_action") return this.openClientActionForm(item.id);
        return this.openTaskForm(item.id);
    }

    exportGovCsv() {
        const rows = this.filteredGovernanceRows;
        if (!rows.length) {
            this.notification.add("No rows to export.", { type: "warning" });
            return;
        }
        const headers = Object.keys(rows[0]).filter((k) => !k.endsWith("_ids"));
        const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const csv = [headers.join(","), ...rows.map((r) => headers.map((h) => esc(r[h])).join(","))].join("\n");
        const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `technical_dashboard_${this.state.activeGovTab}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    }

    printDashboard() {
        window.print();
    }

    setSdlcScope(scope) {
        this.state.sdlcScope = scope;
    }

    selectGovTab(tabKey, scroll = false) {
        this.state.activeGovTab = tabKey;
        this.state.govSearch = "";
        this.state.agingFilter = null;
        this.state.govPage = 1;
        if (scroll) {
            const el = document.getElementById("tdash-governance-panel");
            if (el) {
                el.scrollIntoView({ behavior: "smooth", block: "start" });
            }
        }
    }

    onProjectSearch(ev) {
        this.state.projectSearch = ev.target.value || "";
    }

    setProjectStatusFilter(statusKey) {
        this.state.projectStatusFilter = statusKey;
    }

    toggleProjectSort(field) {
        if (this.state.projectSortBy === field) {
            this.state.projectSortDir = this.state.projectSortDir === "desc" ? "asc" : "desc";
        } else {
            this.state.projectSortBy = field;
            this.state.projectSortDir = "desc";
        }
    }

    onGovSearch(ev) {
        this.state.govSearch = ev.target.value || "";
        this.state.govPage = 1;
    }

    get filteredPortfolio() {
        const list = this.state.data?.project_portfolio || [];
        const q = this.state.projectSearch.trim().toLowerCase();
        const status = this.state.projectStatusFilter;
        const sortBy = this.state.projectSortBy;
        const dir = this.state.projectSortDir === "asc" ? 1 : -1;

        return list
            .filter((p) => {
                if (this.state.ragFilter !== "all" && p.health_key !== this.state.ragFilter) return false;
                if (status !== "all" && p.status_key !== status) return false;
                if (q && !p.name.toLowerCase().includes(q) && !p.owner_name.toLowerCase().includes(q)) {
                    return false;
                }
                return true;
            })
            .sort((a, b) => {
                const av = a[sortBy] ?? 0;
                const bv = b[sortBy] ?? 0;
                if (typeof av === "string") return av.localeCompare(bv) * dir;
                return (av - bv) * dir;
            });
    }

    get filteredGovernanceRows() {
        let rows = this.state.data?.governance_lists?.[this.state.activeGovTab] || [];
        if (this.state.activeGovTab === "overdue" && this.state.agingFilter) {
            rows = rows.filter((r) => {
                const d = r.days_late || 0;
                if (this.state.agingFilter === "1_3") return d >= 1 && d <= 3;
                if (this.state.agingFilter === "4_7") return d >= 4 && d <= 7;
                if (this.state.agingFilter === "8_plus") return d > 7;
                return true;
            });
        }
        const q = this.state.govSearch.trim().toLowerCase();
        if (!q) return rows;
        return rows.filter((r) =>
            Object.values(r).some((v) => String(v || "").toLowerCase().includes(q))
        );
    }

    get govTotalPages() {
        return Math.max(1, Math.ceil(this.filteredGovernanceRows.length / this.state.govPageSize));
    }

    get paginatedGovernanceRows() {
        const page = Math.min(this.state.govPage, this.govTotalPages);
        const start = (page - 1) * this.state.govPageSize;
        return this.filteredGovernanceRows.slice(start, start + this.state.govPageSize);
    }

    setGovPage(page) {
        this.state.govPage = Math.min(Math.max(1, page), this.govTotalPages);
    }

    get sdlcMax() {
        const list = this.state.data?.sdlc_breakdown || [];
        const scope = this.state.sdlcScope;
        return Math.max(1, ...list.map((p) => p[scope] || 0));
    }

    getSdlcValue(phase) {
        return phase[this.state.sdlcScope] || 0;
    }

    getSdlcBarWidth(phase) {
        const val = this.getSdlcValue(phase);
        if (!val) return "0%";
        return `${Math.max(4, Math.round((val / this.sdlcMax) * 100))}%`;
    }

    getCompletionBarWidth(count, total) {
        if (!total || !count) return "0%";
        return `${Math.round((count / total) * 100)}%`;
    }

    get selectedMemberName() {
        if (!this.state.data) return "";
        const found = (this.state.data.team_members || []).find(
            (m) => m.id === this.state.data.selected_user_id
        );
        return found ? found.name : this.state.data.current_user_name;
    }

    get selectedProjectName() {
        if (!this.state.selectedProjectId || !this.state.data?.project_options) return "";
        const found = this.state.data.project_options.find((p) => p.id === this.state.selectedProjectId);
        return found ? found.name : "";
    }

    async toggleClientActionDone(actionId) {
        try {
            const res = await rpc("/project_dashboard_v19c/toggle_client_action", {
                action_id: actionId,
            });
            if (res?.success) {
                this.notification.add("Client action updated.", { type: "success" });
                await this.loadData();
            }
        } catch (err) {
            this.notification.add(err?.message || "Could not update client action.", { type: "danger" });
        }
    }

    openCreateTask() {
        const ctx = {};
        if (this.state.selectedProjectId) {
            ctx.default_project_id = this.state.selectedProjectId;
        }
        if (this.state.mode === "individual" && this.state.selectedUserId) {
            ctx.default_user_ids = [[4, this.state.selectedUserId]];
        }
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: "New Technical Task",
                res_model: "project.task",
                views: [[false, "form"]],
                target: "new",
                context: ctx,
            },
            {
                onClose: () => this.loadData(),
            }
        );
    }

    openTasksByIds(ids, title) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: title || "Tasks",
            res_model: "project.task",
            views: [[false, "list"], [false, "kanban"], [false, "form"]],
            domain: [["id", "in", ids || []]],
            target: "current",
        });
    }

    openSdlcPhaseTasks(phase) {
        const keyMap = { all: "task_ids", main: "main_ids", sub: "sub_ids" };
        const ids = phase[keyMap[this.state.sdlcScope]] || [];
        this.openTasksByIds(ids, `SDLC: ${phase.label}`);
    }

    openTaskForm(taskId) {
        if (!taskId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.task",
            res_id: taskId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openProjectForm(projectId) {
        if (!projectId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.project",
            res_id: projectId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openRiskForm(riskId) {
        if (!riskId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.risk.issue",
            res_id: riskId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openClientActionForm(actionId) {
        if (!actionId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.client.action",
            res_id: actionId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openTimesheets() {
        const domain = [];
        if (this.state.mode === "individual" && this.state.selectedUserId) {
            domain.push(["user_id", "=", this.state.selectedUserId]);
        }
        if (this.state.selectedProjectId) {
            domain.push(["project_id", "=", this.state.selectedProjectId]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Logged Hours",
            res_model: "account.analytic.line",
            views: [[false, "list"], [false, "form"]],
            domain,
            target: "current",
        });
    }
}

registry.category("actions").add("project_technical_dashboard_v19", TechnicalDashboardV19);
