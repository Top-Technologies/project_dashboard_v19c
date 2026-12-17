/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, useState, onMounted, onWillUnmount, useRef } from "@odoo/owl";
import { loadJS } from "@web/core/assets";
import { rpc } from "@web/core/network/rpc";

const CHART_COLORS = ["#3b82f6", "#f59e0b", "#64748b", "#10b981", "#ef4444"];
const V2_PALETTE = [
    "#3b82f6", "#10b981", "#f59e0b", "#8b5cf6",
    "#06b6d4", "#ec4899", "#ef4444", "#6366f1",
    "#14b8a6", "#eab308", "#64748b"
];

async function loadChartJs() {
    if (window.Chart) {
        return;
    }
    try {
        await loadJS("/web/static/lib/Chart/Chart.js");
    } catch (e) {
        console.error("[Dashboard] Error loading bundled Chart.js:", e);
    }
}

export class ProjectDashboard extends Component {
    static template = "project_dashboard_v19c.ProjectDashboard";

    setup() {
        this.action = useService("action");
        this.notification = useService("notification");
        const _storedType = this.props.action?.params?.projectType || window.sessionStorage?.getItem("pd_active_project_type") || "client";
        const initialProjectType = _storedType === "technical" ? "client" : _storedType;
        this.state = useState({
            loading: true,
            data: null,
            error: null,
            projectType: initialProjectType,
            dateFilter: "month",
            expandedTasks: {},
            selectedEmployeeId: null,
            focusedMemberId: null,
            showQuickTaskModal: false,
            submittingQuickTask: false,
            quickTaskError: null,
            quickTaskForm: {
                name: "",
                project_id: "",
                user_ids: [],
                stage_label: "Planning",
                priority: "0",
                date_deadline: "",
                description: "",
            },
            dailyTasksPage: 1,
            dailyTasksPerPage: 7,
            tasksChartMode: initialProjectType === "technical" ? "stage" : "project",
            sdlcTaskScope: "main",
        });
        this.chartProjectStatusRef = useRef("chartProjectStatus");
        this.chartTaskStageRef = useRef("chartTaskStage");
        this.chartOverallPlanRef = useRef("chartOverallPlan");
        this.chartProgressRef = useRef("chartProgress");
        this.chartInternalByProjectRef = useRef("chartInternalByProject");
        this._charts = {};
        onMounted(() => this.loadData());
        onWillUnmount(() => this._destroyCharts());
    }

    toggleSubtasks(taskId) {
        if (!this.state.expandedTasks) {
            this.state.expandedTasks = {};
        }
        this.state.expandedTasks[taskId] = !this.state.expandedTasks[taskId];
    }

    get paginatedDailyTasks() {
        if (!this.state.data || !this.state.data.daily_tasks) {
            return [];
        }
        const tasks = this.state.data.daily_tasks;
        const start = (this.state.dailyTasksPage - 1) * this.state.dailyTasksPerPage;
        return tasks.slice(start, start + this.state.dailyTasksPerPage);
    }

    get totalDailyTasksCount() {
        return (this.state.data && this.state.data.daily_tasks) ? this.state.data.daily_tasks.length : 0;
    }

    get totalDailyTasksPages() {
        const count = this.totalDailyTasksCount;
        return Math.ceil(count / this.state.dailyTasksPerPage) || 1;
    }

    get dailyTasksPageStart() {
        if (this.totalDailyTasksCount === 0) return 0;
        return (this.state.dailyTasksPage - 1) * this.state.dailyTasksPerPage + 1;
    }

    get dailyTasksPageEnd() {
        return Math.min(this.state.dailyTasksPage * this.state.dailyTasksPerPage, this.totalDailyTasksCount);
    }

    nextDailyTasksPage() {
        if (this.state.dailyTasksPage < this.totalDailyTasksPages) {
            this.state.dailyTasksPage++;
        }
    }

    prevDailyTasksPage() {
        if (this.state.dailyTasksPage > 1) {
            this.state.dailyTasksPage--;
        }
    }

    openProjects(domain, name) {
        try {
            window.sessionStorage?.setItem("pd_active_project_type", this.state.projectType);
        } catch (e) {}
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name,
            res_model: "project.project",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            target: "current",
        });
    }

    openTasks(domain, name, context = {}) {
        try {
            window.sessionStorage?.setItem("pd_active_project_type", this.state.projectType);
        } catch (e) {}
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name,
            res_model: "project.task",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                search_default_my_tasks: 0,
                search_default_open_tasks: 0,
                ...context,
            },
            target: "current",
        });
    }

    openInternalRequests() {
        try {
            window.sessionStorage?.setItem("pd_active_project_type", this.state.projectType);
        } catch (e) {}
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Internal Project Requests",
            res_model: "project.internal.request",
            views: [[false, "list"], [false, "form"]],
            domain: [["project_id.x_project_type", "=", "internal"]],
            target: "current",
        });
    }

    openInternalRequestForm(requestId) {
        try {
            window.sessionStorage?.setItem("pd_active_project_type", this.state.projectType);
        } catch (e) {}
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Internal Project Request",
            res_model: "project.internal.request",
            res_id: requestId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openPlannedTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.planned_task_ids) && rep.planned_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.planned_task_ids]], `Planning Phase Tasks (${rep.total_planned})`);
        } else {
            this.openTasks(["|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]], "All Planned Tasks");
        }
    }

    openCompletedTasks() {
        const rep = this.state.data?.delivery_reporting;
        const overview = this.state.data?.task_status_overview;
        const kpis = this.state.data?.kpis;
        const doneIds = rep?.completed_task_ids || overview?.completed_task_ids || kpis?.completed_task_ids;
        if (Array.isArray(doneIds) && doneIds.length > 0) {
            this.openTasks([["id", "in", doneIds]], `Completed Tasks (${doneIds.length})`);
            return;
        }
        const pType = this.state.projectType || 'technical';
        this.openTasks([
            "|", ["state", "in", ["1_done", "done", "04_done"]], ["stage_id.name", "in", ["Done", "Implemented"]],
            "|", ["project_id.x_project_type", "=", pType], ["parent_id.project_id.x_project_type", "=", pType]
        ], "Completed Tasks");
    }

    openRemainingTasks() {
        const overview = this.state.data?.task_status_overview;
        if (overview && Array.isArray(overview.remaining_task_ids) && overview.remaining_task_ids.length > 0) {
            this.openTasks([["id", "in", overview.remaining_task_ids]], `Remaining Tasks (${overview.remaining_count})`);
            return;
        }
        this.openTasks([
            ["state", "not in", ["1_done", "done", "04_done", "1_canceled", "cancelled"]],
            "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
        ], "Remaining Tasks");
    }

    openCompletedOnTimeTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.on_time_task_ids) && rep.on_time_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.on_time_task_ids]], `Completed On Time Tasks (${rep.completed_on_time})`);
        } else {
            this.openTasks([
                ["state", "in", ["1_done", "done"]],
                "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "Completed On Time Tasks");
        }
    }

    openCompletedDelayedTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.delayed_task_ids) && rep.delayed_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.delayed_task_ids]], `Completed Delayed Tasks (${rep.completed_delayed})`);
        } else {
            this.openTasks([
                ["state", "in", ["1_done", "done"]],
                "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "Completed Delayed Tasks");
        }
    }

    openActiveOnTrackTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.on_track_task_ids) && rep.on_track_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.on_track_task_ids]], `In Development Tasks (${rep.active_on_track})`);
        } else {
            this.openTasks([
                ["stage_id.name", "=", "In Development"],
                "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "In Development Tasks");
        }
    }

    openActiveOverdueTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.overdue_task_ids) && rep.overdue_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.overdue_task_ids]], `Active Delayed / Overdue Tasks (${rep.active_overdue})`);
        } else {
            this.openTasks([
                ["x_is_overdue", "=", true],
                ["state", "not in", ["1_done", "done", "1_canceled", "cancelled"]],
                "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "Active Delayed / Overdue Tasks");
        }
    }

    openCancelledTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.cancelled_task_ids) && rep.cancelled_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.cancelled_task_ids]], `Cancelled Tasks (${rep.cancelled})`);
        } else {
            this.openTasks([
                ["state", "in", ["1_canceled", "cancelled"]],
                "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "Cancelled Tasks");
        }
    }

    openAllPlannedTasks() {
        const rep = this.state.data?.delivery_reporting;
        if (rep && Array.isArray(rep.planned_task_ids) && rep.planned_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.planned_task_ids]], `Planning Phase Tasks (${rep.total_planned})`);
        } else if (rep && Array.isArray(rep.all_task_ids) && rep.all_task_ids.length > 0) {
            this.openTasks([["id", "in", rep.all_task_ids]], `All Planned Deliverables (${rep.total_planned})`);
        } else {
            this.openPlannedTasks();
        }
    }

    openProjectTasks(projectId, projectName) {
        if (projectId) {
            this.openTasks([
                ["project_id", "=", projectId]
            ], (projectName || "Project") + " Tasks");
        } else {
            this.openTasks([
                "|",
                ["project_id.x_project_type", "=", this.state.projectType],
                ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], "Other Technical Tasks");
        }
    }

    openStageTasks(stage) {
        if (!stage) return;
        if (stage.task_ids && stage.task_ids.length) {
            this.openTasks([["id", "in", stage.task_ids]], stage.label + " Tasks (" + stage.count + ")");
        } else {
            this.openTasks([
                ["stage_id.name", "=ilike", stage.label],
                "|",
                ["project_id.x_project_type", "=", this.state.projectType],
                ["parent_id.project_id.x_project_type", "=", this.state.projectType]
            ], stage.label + " Tasks");
        }
    }

    openProjectForm(projectId) {
        if (!projectId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.project",
            views: [[false, "form"]],
            res_id: projectId,
            target: "current",
        });
    }

    openTaskForm(taskId) {
        if (!taskId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.task",
            views: [[false, "form"]],
            res_id: taskId,
            target: "current",
        });
    }

    openDailyLog(logId) {
        if (!logId || !this.state.data?.daily_logs_enabled) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Daily Log",
            res_model: "project.task.log",
            views: [[false, "form"]],
            res_id: logId,
            target: "current",
        });
    }

    openDailyLogs() {
        if (!this.state.data?.daily_logs_enabled) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Daily Logs",
            res_model: "project.task.log",
            views: [[false, "list"], [false, "form"]],
            domain: this.state.data.daily_log_domain || [["id", "=", 0]],
            target: "current",
        });
    }

    openUserTasks(userId, userName) {
        if (!userId) return;
        this.openTasks(
            [["user_ids", "in", [userId]]],
            (userName || "User") + "'s Tasks"
        );
    }

    setProjectType(type) {
        if (this.state.projectType !== type) {
            this.state.projectType = type;
            try {
                window.sessionStorage?.setItem("pd_active_project_type", type);
            } catch (e) {}
            if (type === "technical") {
                this.state.tasksChartMode = "stage";
            }
            this.state.selectedEmployeeId = null;
            this.state.focusedMemberId = null;
            this.loadData();
        }
    }

    get focusedMember() {
        const memberId = this.state.focusedMemberId;
        const roster = this.state.data?.performance_roster || [];
        if (!memberId) {
            return null;
        }
        return roster.find((member) => member.user_id === memberId) || null;
    }

    focusTeamMember(userId) {
        this.state.focusedMemberId = this.state.focusedMemberId === userId ? null : userId;
    }

    clearTeamFocus() {
        this.state.focusedMemberId = null;
    }

    workloadBar(percent) {
        const value = Number(percent) || 0;
        return Math.max(0, Math.min(value, 100));
    }

    openPerformanceTasks(ids, name) {
        const taskIds = Array.isArray(ids) ? ids : [];
        if (!taskIds.length) {
            this.notification.add("No records match this measure.", { type: "warning" });
            return;
        }
        this.openTasks([["id", "in", taskIds]], name);
    }

    openPerformanceRisks(ids, name) {
        const riskIds = Array.isArray(ids) ? ids : [];
        if (!riskIds.length) {
            this.notification.add("No open risks match this measure.", { type: "warning" });
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Open Risks",
            res_model: "project.risk.issue",
            views: [[false, "list"], [false, "form"]],
            domain: [["id", "in", riskIds]],
            target: "current",
        });
    }

    openRiskForm(riskId) {
        if (!riskId) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Risk / Issue",
            res_model: "project.risk.issue",
            res_id: riskId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onSelectEmployee(employeeId) {
        if (employeeId === "all" || this.state.selectedEmployeeId === employeeId) {
            this.state.selectedEmployeeId = null;
        } else {
            this.state.selectedEmployeeId = employeeId;
        }
        this.loadData();
    }

    openQuickTaskModal(employeeId = null, projectId = null) {
        const projects = this.state.data?.quick_task_projects || [];
        const defaultProjectId = projectId || (projects.length > 0 ? projects[0].id : "");
        const targetUserId = employeeId || this.state.selectedEmployeeId;
        const userIds = targetUserId ? [targetUserId] : [];
        const todayStr = new Date().toISOString().split("T")[0];

        this.state.quickTaskForm = {
            name: "",
            project_id: defaultProjectId,
            user_ids: userIds,
            stage_label: "Planning",
            priority: "0",
            date_deadline: todayStr,
            description: "",
        };
        this.state.quickTaskError = null;
        this.state.showQuickTaskModal = true;
    }

    closeQuickTaskModal() {
        this.state.showQuickTaskModal = false;
        this.state.quickTaskError = null;
    }

    onQuickTaskFieldChange(field, ev) {
        if (field === "user_ids") {
            const val = ev.target.value;
            this.state.quickTaskForm.user_ids = val ? [parseInt(val)] : [];
        } else {
            this.state.quickTaskForm[field] = ev.target.value;
        }
    }

    async submitQuickTask() {
        if (!this.state.quickTaskForm.name.trim()) {
            this.state.quickTaskError = "Please enter a task title.";
            return;
        }
        if (!this.state.quickTaskForm.project_id) {
            this.state.quickTaskError = "Please select a project.";
            return;
        }

        this.state.submittingQuickTask = true;
        this.state.quickTaskError = null;

        try {
            const response = await fetch("/project_dashboard_v19c/create_quick_task", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({
                    jsonrpc: "2.0",
                    method: "call",
                    params: {
                        name: this.state.quickTaskForm.name.trim(),
                        project_id: this.state.quickTaskForm.project_id,
                        user_ids: this.state.quickTaskForm.user_ids,
                        stage_label: this.state.quickTaskForm.stage_label,
                        priority: this.state.quickTaskForm.priority,
                        date_deadline: this.state.quickTaskForm.date_deadline || null,
                        description: this.state.quickTaskForm.description || null,
                    },
                }),
            });
            const result = await response.json();
            if (result.error) {
                this.state.quickTaskError = result.error.data?.message || result.error.message;
                this.state.submittingQuickTask = false;
                return;
            }
            if (result.result?.error) {
                this.state.quickTaskError = result.result.error;
                this.state.submittingQuickTask = false;
                return;
            }

            this.state.showQuickTaskModal = false;
            this.state.submittingQuickTask = false;
            if (this.notification) {
                this.notification.add("Task created successfully!", { type: "success" });
            }
            await this.loadData();
        } catch (err) {
            console.error("[Dashboard] Error creating task:", err);
            this.state.quickTaskError = err.message || "Failed to create task.";
            this.state.submittingQuickTask = false;
        }
    }

    onDateFilterChange(ev) {
        this.state.dateFilter = ev.target.value;
        this.loadData();
    }

    onKpiTotalProjectsClick() {
        this.openProjects([["x_project_type", "=", this.state.projectType]], "All Projects");
    }

    onKpiActiveProjectsClick() {
        if (this.state.projectType === "technical" && this.state.data?.active_project_ids?.length > 0) {
            this.openProjects([["id", "in", this.state.data.active_project_ids], ["x_project_type", "=", "technical"]], "Active Projects (Daily Logged)");
        } else {
            this.openProjects([["x_project_status", "=", "in_progress"], ["x_project_type", "=", this.state.projectType]], "Active Projects");
        }
    }

    onKpiActiveTasksClick() {
        this.openTasks([
            "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType],
            ["stage_id.name", "not in", ["Implemented", "Done", "Cancelled"]]
        ], "Active Technical Tasks");
    }

    onStageFilterClick(stageName) {
        if (!stageName) return;
        this.openTasks([
            "|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType],
            ["stage_id.name", "=", stageName]
        ], `Tasks in ${stageName}`);
    }

    onKpiOnHoldProjectsClick() {
        this.openProjects([["x_project_status", "=", "on_hold"], ["x_project_type", "=", this.state.projectType]], "On Hold Projects");
    }

    onKpiCompletedProjectsClick() {
        this.openProjects([["x_project_status", "=", "done"], ["x_project_type", "=", this.state.projectType]], "Completed Projects");
    }

    onKpiCancelledProjectsClick() {
        this.openProjects([["x_project_status", "=", "cancelled"], ["x_project_type", "=", this.state.projectType]], "Cancelled Projects");
    }

    onKpiTotalTasksClick() {
        this.openTasks(["|", ["project_id.x_project_type", "=", this.state.projectType], ["parent_id.project_id.x_project_type", "=", this.state.projectType]], "All Tasks");
    }

    onKpiMainTasksClick() {
        this.openTasks([
            ["parent_id", "=", false],
            ["project_id.x_project_type", "=", this.state.projectType]
        ], "Main Tasks");
    }

    onKpiSubtasksClick() {
        const subtaskIds = this.state.data?.subtask_ids;
        if (this.state.projectType !== "client" && Array.isArray(subtaskIds) && subtaskIds.length > 0) {
            this.openTasks([["id", "in", subtaskIds]], "Subtasks", { subtask_action: true });
        } else {
            this.openTasks(
                [["parent_id", "!=", false], ["project_id.x_project_type", "=", this.state.projectType]],
                "Subtasks",
                { subtask_action: true }
            );
        }
    }

    onKpiOverdueTasksClick() {
        this.openTasks([["x_is_overdue", "=", true], ["project_id.x_project_type", "=", this.state.projectType]], "Overdue Tasks");
    }

    onTopProjectClick(projectId) {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "project_detail_dashboard_v19c",
            name: "Project Dashboard",
            params: { project_id: projectId, projectType: this.state.projectType },
        });
    }

    onDetailedDashboardClick() {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "project_detail_dashboard_v19c",
            name: "Detailed Dashboard",
            params: { projectType: this.state.projectType },
        });
    }

    openTeamWorkspaces() {
        this.action.doAction({
            type: "ir.actions.client",
            tag: "project_team_workspaces_hub",
            name: "Team Workspaces",
            target: "current",
        });
    }

    onResourceUtilizationClick(userId, userName) {
        if (this.state.projectType !== "client") {
            this.openTasks([["user_ids", "in", [userId]], ["project_id.x_project_type", "=", this.state.projectType]], (userName || "User") + "'s Tasks");
        } else {
            this.openUserTasks(userId, userName);
        }
    }

    onOverdueTaskClick(taskId) {
        this.openTaskForm(taskId);
    }

    onUpcomingDeadlineClick(taskId) {
        this.openTaskForm(taskId);
    }

    onRecentTaskClick(taskId) {
        this.openTaskForm(taskId);
    }

    async loadData() {
        try {
            // Reset scroll position on all possible containers
            const selectors = [
                ".o_project_dashboard",
                ".o_content",
                ".o_action_manager",
                ".o_main_content",
                ".o_view_controller",
            ];
            for (const sel of selectors) {
                const el = document.querySelector(sel);
                if (el) el.scrollTop = 0;
            }
            window.scrollTo(0, 0);
        } catch (_) {}
        this.state.loading = true;
        this.state.error = null;
        this.state.data = null;
        this.state.dailyTasksPage = 1;
        try {
            const params = {
                project_type: this.state.projectType,
                date_filter: this.state.dateFilter,
            };
            if (this.state.projectType === "technical" && this.state.selectedEmployeeId) {
                params.employee_id = this.state.selectedEmployeeId;
            }
            const response = await fetch("/project_dashboard_v19c/data", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params }),
            });
            if (!response.ok) {
                throw new Error(`Server returned HTTP ${response.status} (${response.statusText || 'Error'}).`);
            }
            const contentType = response.headers.get("content-type") || "";
            if (!contentType.includes("application/json")) {
                throw new Error("Server returned an invalid HTML response instead of JSON.");
            }
            const result = await response.json();
            if (result.error) {
                this.state.error = result.error.data
                    ? result.error.data.message
                    : result.error.message;
                this.state.loading = false;
                return;
            }
            this.state.data = result.result;
            this.state.loading = false;
            await this._waitForDOM();
            await this._renderCharts();
        } catch (e) {
            console.error("[Dashboard] Load error:", e);
            this.state.error = e.message || "Unexpected error loading dashboard.";
            this.state.loading = false;
        }
    }

    _waitForDOM() {
        return new Promise((resolve) => {
            requestAnimationFrame(() => {
                requestAnimationFrame(resolve);
            });
        });
    }

    _destroyCharts() {
        Object.values(this._charts).forEach((c) => c && c.destroy());
        this._charts = {};
    }

    async _renderCharts() {
        if (!this.state.data) return;
        try {
            await loadChartJs();
        } catch (e) {
            console.error("[Dashboard] Chart.js load failed:", e);
            return;
        }
        if (!window.Chart) {
            console.error("[Dashboard] Chart.js not available after load.");
            return;
        }
        this._destroyCharts();

        if (this.state.projectType === 'internal' || this.state.projectType === 'technical') {
            this._renderInternalProjectStatusChart();
            this._renderRightTaskChart();
            if (this.state.projectType === 'internal') {
                this._renderInternalByProjectChart();
            }
        } else {
            this._renderClientProjectStatusChart();
            this._renderClientTaskStageChart();
            this._renderClientProgressChart();
        }
    }

    setTasksChartMode(mode) {
        this.state.tasksChartMode = mode;
        this._renderRightTaskChart();
    }

    setSdlcTaskScope(scope) {
        this.state.sdlcTaskScope = scope;
        this._renderInternalTaskStageChart();
    }

    _renderRightTaskChart() {
        if (this.state.projectType === 'technical' || this.state.tasksChartMode === 'stage') {
            this._renderInternalTaskStageChart();
        } else {
            this._renderTasksByProjectChart();
        }
    }

    _renderOverallPlanChart() {
        return this._renderInternalProjectStatusChart();
    }

    _renderTasksByProjectChart() {
        const el = this.chartTaskStageRef && this.chartTaskStageRef.el;
        if (!el || !window.Chart) return;
        if (this._charts.taskStage) {
            this._charts.taskStage.destroy();
            delete this._charts.taskStage;
        }
        if (this._charts.tasksByProject) {
            this._charts.tasksByProject.destroy();
            delete this._charts.tasksByProject;
        }
        const data = (this.state.data && this.state.data.tasks_by_project) || [];
        this._charts.tasksByProject = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: data.map((d) => d.name),
                datasets: [{
                    data: data.map((d) => d.count),
                    backgroundColor: data.map((d) => d.color),
                    borderColor: "#ffffff",
                    borderWidth: 2.5,
                    hoverBorderColor: "#ffffff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "74%",
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements) => {
                    if (!elements.length) return;
                    const slice = data[elements[0].index];
                    if (slice && slice.project_id) {
                        this.openProjectTasks(slice.project_id, slice.name);
                    } else {
                        this.onKpiTotalTasksClick();
                    }
                },
                plugins: {
                    legend: {
                        display: false,
                    },
                    tooltip: {
                        callbacks: {
                            label: (ctx) => {
                                const slice = data[ctx.dataIndex];
                                return ` ${slice.name}: ${ctx.raw} tasks (${slice.pct}%)`;
                            },
                        },
                    },
                },
            },
        });
    }

    _renderInternalProjectStatusChart() {
        const el = (this.chartProjectStatusRef && this.chartProjectStatusRef.el) || (this.chartOverallPlanRef && this.chartOverallPlanRef.el);
        if (!el || !window.Chart) return;
        const ov = this.state.data.task_status_overview || {
            completed_count: (this.state.data.kpis && this.state.data.kpis.completed_tasks) || 0,
            remaining_count: Math.max(0, ((this.state.data.kpis && this.state.data.kpis.total_tasks) || 0) - ((this.state.data.kpis && this.state.data.kpis.completed_tasks) || 0)),
            total_tasks: (this.state.data.kpis && this.state.data.kpis.total_tasks) || 0,
            completed_pct: 0,
            remaining_pct: 0,
        };
        const total = ov.total_tasks || (ov.completed_count + ov.remaining_count);
        if (!ov.completed_pct && total > 0) {
            ov.completed_pct = Math.round((ov.completed_count * 100) / total);
            ov.remaining_pct = Math.max(0, 100 - ov.completed_pct);
        }
        this._charts.projectStatus = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: ["Completed", "Remaining"],
                datasets: [{
                    data: [ov.completed_count, ov.remaining_count],
                    backgroundColor: ["#22c55e", "#cbd5e1"],
                    hoverBackgroundColor: ["#16a34a", "#94a3b8"],
                    borderColor: "#ffffff",
                    borderWidth: 3,
                    hoverOffset: 3,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "74%",
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements) => {
                    if (!elements.length) return;
                    if (elements[0].index === 0) {
                        this.openCompletedTasks();
                    } else {
                        this.openRemainingTasks();
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: (ctx) => {
                                const count = ctx.raw;
                                const pct = ctx.dataIndex === 0 ? ov.completed_pct : ov.remaining_pct;
                                return ` ${ctx.label}: ${count} tasks (${pct}%)`;
                            },
                        },
                    },
                },
            },
        });
    }

    _renderInternalTaskStageChart() {
        const el = this.chartTaskStageRef && this.chartTaskStageRef.el;
        if (!el || !window.Chart) return;
        if (this._charts.tasksByProject) {
            this._charts.tasksByProject.destroy();
            delete this._charts.tasksByProject;
        }
        if (this._charts.taskStage) {
            this._charts.taskStage.destroy();
            delete this._charts.taskStage;
        }
        let allStages = [];
        if (this.state.sdlcTaskScope === "subtask") {
            allStages = (this.state.data && this.state.data.subtasks_by_stage) || [];
        } else {
            allStages = (this.state.data && (this.state.data.main_tasks_by_stage || this.state.data.tasks_by_stage)) || [];
        }
        const activeStages = allStages.filter((d) => d.count > 0);
        const chartData = activeStages.length > 0 ? activeStages : allStages;

        this._charts.taskStage = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: chartData.map((d) => d.label),
                datasets: [{
                    data: chartData.map((d) => d.count),
                    backgroundColor: chartData.map((d) => d.color || "#64748b"),
                    borderColor: "#ffffff",
                    borderWidth: 2.5,
                    hoverBorderColor: "#ffffff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "70%",
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements) => {
                    if (!elements.length) return;
                    const slice = chartData[elements[0].index];
                    if (slice) {
                        this.openStageTasks(slice);
                    }
                },
                plugins: {
                    legend: {
                        display: false,
                    },
                    tooltip: {
                        callbacks: {
                            label: (ctx) => {
                                const slice = chartData[ctx.dataIndex];
                                return ` ${slice.label}: ${ctx.raw} tasks (${slice.pct}%)`;
                            },
                        },
                    },
                },
            },
        });
    }

    _renderInternalByProjectChart() {
        const el = this.chartInternalByProjectRef && this.chartInternalByProjectRef.el;
        if (!el || !window.Chart) return;
        if (this._charts.internalByProject) {
            this._charts.internalByProject.destroy();
            delete this._charts.internalByProject;
        }
        const data = (this.state.data && this.state.data.tasks_by_project) || [];
        if (!data.length) return;
        this._charts.internalByProject = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: data.map((d) => d.name),
                datasets: [{
                    data: data.map((d) => d.count),
                    backgroundColor: data.map((d) => d.color),
                    borderColor: "#ffffff",
                    borderWidth: 2.5,
                    hoverBorderColor: "#ffffff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "70%",
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements) => {
                    if (!elements.length) return;
                    const slice = data[elements[0].index];
                    if (slice && slice.project_id) {
                        this.openProjectTasks(slice.project_id, slice.name);
                    } else {
                        this.onKpiTotalTasksClick();
                    }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: (ctx) => {
                                const slice = data[ctx.dataIndex];
                                return ` ${slice.name}: ${ctx.raw} tasks (${slice.pct}%)`;
                            },
                        },
                    },
                },
            },
        });
    }

    _renderClientProjectStatusChart() {
        const el = this.chartProjectStatusRef.el;
        if (!el || !window.Chart) return;
        const data = this.state.data.projects_by_status;
        this._charts.projectStatus = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: data.map((d) => d.label),
                datasets: [{
                    data: data.map((d) => d.count),
                    backgroundColor: CHART_COLORS,
                    borderWidth: 2,
                    borderColor: "#fff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { position: "right", labels: { boxWidth: 14, font: { size: 12 } } },
                    tooltip: { callbacks: { label: (ctx) => " " + ctx.label + ": " + ctx.raw } },
                },
                cutout: "60%",
                onClick: (evt, elements) => {
                    if (!elements.length) return;
                    const slice = data[elements[0].index];
                    if (slice) {
                        this.openProjects([["x_project_status", "=", slice.key]], slice.label + " Projects");
                    }
                },
            },
        });
    }

    _renderClientTaskStageChart() {
        const el = this.chartTaskStageRef.el;
        if (!el || !window.Chart) return;
        const data = this.state.data.tasks_by_stage;
        this._charts.taskStage = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: data.map((d) => d.label),
                datasets: [{
                    data: data.map((d) => d.count),
                    backgroundColor: CHART_COLORS,
                    borderWidth: 2,
                    borderColor: "#fff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: "right", labels: { boxWidth: 14, font: { size: 12 } } } },
                cutout: "60%",
                onClick: (evt, elements) => {
                    if (!elements.length) return;
                    const slice = data[elements[0].index];
                    if (slice) {
                        this.openTasks([["stage_id.name", "=", slice.label]], slice.label + " Tasks");
                    }
                },
            },
        });
    }

    _renderClientProgressChart() {
        const el = this.chartProgressRef.el;
        if (!el || !window.Chart) return;
        const data = this.state.data.project_progress || [];
        this._charts.progress = new window.Chart(el, {
            type: "bar",
            data: {
                labels: data.map((item) => item.label),
                datasets: [{
                    label: "Projects",
                    data: data.map((item) => item.count),
                    backgroundColor: ["#dc3545", "#fd7e14", "#ffc107", "#20c997", "#28a745"],
                    borderRadius: 4,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    y: { beginAtZero: true, ticks: { stepSize: 1, precision: 0 }, grid: { color: "rgba(0,0,0,0.05)" } },
                    x: { grid: { display: false } },
                },
                onClick: (event, elements) => {
                    if (!elements.length) return;
                    const bucket = data[elements[0].index];
                    if (bucket && bucket.project_ids && bucket.project_ids.length) {
                        this.openProjects([["id", "in", bucket.project_ids]], "Projects at " + bucket.label + " Progress");
                    }
                },
            },
        });
    }

}

registry.category("actions").add("project_dashboard_v19c", ProjectDashboard);

export class ProjectDetailDashboard extends Component {
    static template = "project_dashboard_v19c.ProjectDetailDashboard";

    setup() {
        this.action = useService("action");
        this.state = useState({
            loading: true,
            data: null,
            error: null,
            projectsList: [],
            selectedProjectId: this.props.action.params?.project_id || this.props.action.context?.project_id || null,
            projectType: this.props.action.params?.projectType || 'client',
            dateFilter: "month",
            detailViewMode: (this.props.action.params?.projectType === 'technical' || this.props.action.params?.projectType === 'internal') ? 'employees' : 'project',
            expandedTasks: {},
            showAllPhases: false,
            dailyTasksPage: 1,
            dailyTasksPerPage: 6,
            tasksChartMode: "project",
        });
        this.chartTasksStatusRef = useRef("chartTasksStatus");
        this.chartTasksConsultantRef = useRef("chartTasksConsultant");
        this.chartWorkloadRef = useRef("chartWorkload");
        this.chartDetailProgressRef = useRef("chartDetailProgress");
        this.chartDetailTaskStageRef = useRef("chartDetailTaskStage");
        this.chartOverallPlanRef = useRef("chartOverallPlan");
        this._charts = {};

        onMounted(async () => {
            await this.loadProjectsList();
            if (this.state.selectedProjectId) {
                this.loadProjectDetail(this.state.selectedProjectId);
            } else if (this.state.projectsList.length > 0) {
                this.state.selectedProjectId = this.state.projectsList[0].id;
                this.loadProjectDetail(this.state.selectedProjectId);
            }
        });
        onWillUnmount(() => this._destroyCharts());
    }

    toggleSubtasks(taskId) {
        if (!this.state.expandedTasks) {
            this.state.expandedTasks = {};
        }
        this.state.expandedTasks[taskId] = !this.state.expandedTasks[taskId];
    }

    get paginatedDailyTasks() {
        if (!this.state.data || !this.state.data.daily_tasks) {
            return [];
        }
        const tasks = this.state.data.daily_tasks;
        const start = (this.state.dailyTasksPage - 1) * this.state.dailyTasksPerPage;
        return tasks.slice(start, start + this.state.dailyTasksPerPage);
    }

    get totalDailyTasksCount() {
        return (this.state.data && this.state.data.daily_tasks) ? this.state.data.daily_tasks.length : 0;
    }

    get totalDailyTasksPages() {
        const count = this.totalDailyTasksCount;
        return Math.ceil(count / this.state.dailyTasksPerPage) || 1;
    }

    get dailyTasksPageStart() {
        if (this.totalDailyTasksCount === 0) return 0;
        return (this.state.dailyTasksPage - 1) * this.state.dailyTasksPerPage + 1;
    }

    get dailyTasksPageEnd() {
        return Math.min(this.state.dailyTasksPage * this.state.dailyTasksPerPage, this.totalDailyTasksCount);
    }

    nextDailyTasksPage() {
        if (this.state.dailyTasksPage < this.totalDailyTasksPages) {
            this.state.dailyTasksPage++;
        }
    }

    prevDailyTasksPage() {
        if (this.state.dailyTasksPage > 1) {
            this.state.dailyTasksPage--;
        }
    }

    openTasks(domain, name, context = {}) {
        const ctx = {
            search_default_my_tasks: 0,
            search_default_open_tasks: 0,
            ...context,
        };
        const selectedProjectId = Number(this.state.selectedProjectId);
        if (Number.isInteger(selectedProjectId) && selectedProjectId > 0) {
            ctx.default_project_id = selectedProjectId;
        } else {
            // "all" is a dashboard filter, not a project ID. Passing it as
            // default_project_id makes the task template widget call the
            // project model with the characters a/l/l as record IDs.
            delete ctx.default_project_id;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Project Tasks",
            res_model: "project.task",
            views: [[false, "list"], [false, "form"]],
            domain: domain || [],
            context: ctx,
            target: "current",
        });
    }

    openDailyLog(logId) {
        if (!logId || !this.state.data?.daily_logs_enabled) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Daily Log",
            res_model: "project.task.log",
            views: [[false, "form"]],
            res_id: logId,
            target: "current",
        });
    }

    openDailyLogs() {
        if (!this.state.data?.daily_logs_enabled) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Daily Logs",
            res_model: "project.task.log",
            views: [[false, "list"], [false, "form"]],
            domain: this.state.data.daily_log_domain || [["id", "=", 0]],
            target: "current",
        });
    }

    // ---- Technical detail redesign: view-model getters -------------------
    get techSummary() {
        const d = this.state.data || {};
        const k = d.kpis || {};
        const total = (d.project && d.project.total_tasks) || 0;
        const done = (d.project && d.project.done_tasks) || 0;
        const pct = total ? Math.round((done * 100) / total) : 0;
        const circ = 2 * Math.PI * 34;
        const hours = Number(k.total_timesheet_hours);
        return {
            total,
            done,
            remaining: Math.max(0, total - done),
            pct,
            circ: circ.toFixed(1),
            dash: ((pct / 100) * circ).toFixed(1),
            hours: Number.isFinite(hours) ? (Math.round(hours * 10) / 10).toString() : "0",
            people: k.timesheet_people_count || 0,
        };
    }

    get techStageSegments() {
        const rows = (this.state.data && this.state.data.tasks_by_stage) || [];
        const total = rows.reduce((sum, r) => sum + (r.count || 0), 0) || 1;
        return rows
            .filter((r) => r.count > 0)
            .map((r, i) => ({
                ...r,
                width: ((r.count * 100) / total).toFixed(2),
                color: V2_PALETTE[i % V2_PALETTE.length],
            }));
    }

    get techTeam() {
        const rows = (this.state.data && this.state.data.resource_utilization) || [];
        return rows.map((r) => {
            const parts = (r.name || "?").trim().split(/\s+/);
            const initials = ((parts[0] || "?")[0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
            const util = Number(r.utilization) || 0;
            return { ...r, initials, barPct: Math.max(0, Math.min(util, 100)) };
        });
    }

    get techAttention() {
        const d = this.state.data || {};
        const overdue = (d.overdue_task_data || []).map((t) => ({
            id: t.id,
            name: t.name,
            meta: t.project || t.assignees || "",
            when: t.time_ago,
            kind: "overdue",
        }));
        const seen = new Set(overdue.map((t) => t.id));
        const upcoming = (d.upcoming_deadlines || [])
            .filter((t) => !seen.has(t.id))
            .map((t) => ({ id: t.id, name: t.name, meta: "", when: t.deadline, kind: "upcoming" }));
        return [...overdue, ...upcoming].slice(0, 6);
    }

    toggleAllPhases() {
        this.state.showAllPhases = !this.state.showAllPhases;
    }

    openStageTasks(stage) {
        if (!stage) return;
        const taskIds = Array.isArray(stage.task_ids) ? stage.task_ids : [];
        let domain;
        if (taskIds.length) {
            // Match the tasks counted by the dashboard, including subtasks
            // whose project_id may not be populated directly.
            domain = [["id", "in", taskIds]];
        } else if (stage.stage_id) {
            if (this.state.data?.is_employee_view && this.state.data?.employee_id) {
                domain = [["user_ids", "in", [this.state.data.employee_id]], ["project_id.x_project_type", "=", "technical"], ["stage_id", "=", stage.stage_id]];
            } else if (this.state.data?.is_all_team_view || this.state.selectedProjectId === 'all') {
                domain = [["project_id.x_project_type", "=", "technical"], ["stage_id", "=", stage.stage_id]];
            } else {
                domain = [
                    ["project_id", "=", this.state.selectedProjectId],
                    ["stage_id", "=", stage.stage_id],
                ];
            }
        } else {
            // Keep the drill-down working if the client is still paired with
            // a cached controller response that predates task_ids/stage_id.
            if (this.state.data?.is_employee_view && this.state.data?.employee_id) {
                domain = [["user_ids", "in", [this.state.data.employee_id]], ["project_id.x_project_type", "=", "technical"], ["stage_id.name", "=", stage.label]];
            } else if (this.state.data?.is_all_team_view || this.state.selectedProjectId === 'all') {
                domain = [["project_id.x_project_type", "=", "technical"], ["stage_id.name", "=", stage.label]];
            } else {
                domain = [
                    ["project_id", "=", this.state.selectedProjectId],
                    ["stage_id.name", "=", stage.label],
                ];
            }
        }
        this.openTasks(domain, stage.label + " Tasks");
    }

    openPhaseTasks(phase) {
        if (!phase) return;
        this.openStageTasks({
            label: phase.phase,
            stage_id: phase.stage_id,
            task_ids: phase.task_ids,
        });
    }

    openResourceTasks(resource) {
        if (!resource) return;
        if (this.state.projectType === 'technical' && (resource.id || resource.user_id)) {
            const uid = resource.id || resource.user_id;
            this.selectEmployee(uid);
            return;
        }
        const taskIds = Array.isArray(resource.task_ids) ? resource.task_ids : [];
        const domain = taskIds.length
            ? [["id", "in", taskIds]]
            : [["project_id", "=", this.state.selectedProjectId], ["user_ids", "in", [resource.user_id]]];
        this.openTasks(domain, (resource.name || "Resource") + "'s Tasks");
    }

    selectEmployee(empId) {
        if (!empId) return;
        const targetId = String(empId).startsWith('emp_') ? empId : `emp_${empId}`;
        this.state.selectedProjectId = targetId;
        this.loadProjectDetail(targetId);
    }

    openAllResourceTasks() {
        const taskIds = this.state.data?.resource_task_ids || [];
        this.openTasks([["id", "in", taskIds]], "Assigned Project Tasks");
    }

    openProjects(domain, name) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Projects",
            res_model: "project.project",
            views: [[false, "list"], [false, "form"]],
            domain: domain || [],
            target: "current",
        });
    }

    onKpiTotalTasksClick() {
        if (this.state.data?.project?.all_task_ids && this.state.data.project.all_task_ids.length > 0) {
            this.openTasks([["id", "in", this.state.data.project.all_task_ids]], "Project Tasks");
        } else {
            this.openTaskCategory("all");
        }
    }

    openCompletedTasks() {
        const doneIds = this.state.data?.project?.done_task_ids;
        if (Array.isArray(doneIds) && doneIds.length) {
            this.openTasks([["id", "in", doneIds]], "Completed Tasks");
        } else {
            this.openTaskCategory("completed");
        }
    }

    openRemainingTasks() {
        const remIds = this.state.data?.project?.remaining_task_ids;
        if (Array.isArray(remIds) && remIds.length) {
            this.openTasks([["id", "in", remIds]], "Remaining (Planned) Tasks");
        } else {
            this.openTaskCategory("active");
        }
    }

    openPlannedTasks() {
        const planIds = this.state.data?.project?.all_task_ids;
        if (Array.isArray(planIds) && planIds.length) {
            this.openTasks([["id", "in", planIds]], "All Planned Tasks");
        } else {
            this.openTaskCategory("all");
        }
    }

    openTaskCategory(category) {
        const projectId = this.state.selectedProjectId;
        let base = [];
        if (this.state.data?.is_employee_view && this.state.data?.employee_id) {
            base = [["user_ids", "in", [this.state.data.employee_id]], ["project_id.x_project_type", "=", "technical"]];
        } else if (this.state.data?.is_all_team_view || projectId === 'all') {
            base = [["project_id.x_project_type", "=", "technical"]];
        } else {
            base = [["project_id", "=", projectId]];
        }
        const subtaskIds = this.state.data?.subtask_ids;
        let subtaskDomain;
        if (Array.isArray(subtaskIds) && subtaskIds.length > 0) {
            subtaskDomain = [["id", "in", subtaskIds]];
        } else if (this.state.data?.is_employee_view && this.state.data?.employee_id) {
            subtaskDomain = [["parent_id", "!=", false], ["user_ids", "in", [this.state.data.employee_id]], ["project_id.x_project_type", "=", "technical"]];
        } else if (this.state.data?.is_all_team_view || projectId === 'all') {
            subtaskDomain = [["parent_id", "!=", false], ["project_id.x_project_type", "=", "technical"]];
        } else {
            subtaskDomain = ["|", ["project_id", "=", projectId], ["parent_id.project_id", "=", projectId], ["parent_id", "!=", false]];
        }

        const filters = {
            all: [base, "Project Tasks", {}],
            active: [[...base, ["stage_id.name", "!=", "Done"], ["state", "!=", "1_done"]], "Active Tasks", {}],
            planning: [[...base, ["stage_id.name", "ilike", "plan"]], "Planning Tasks", {}],
            rework: [[...base, ["stage_id.name", "ilike", "rework"]], "Rework Tasks", {}],
            completed: [[...base, "|", ["stage_id.name", "=", "Done"], ["state", "=", "1_done"]], "Completed Tasks", {}],
            overdue: Array.isArray(this.state.data?.overdue_task_ids)
                ? [[["id", "in", this.state.data.overdue_task_ids]], "Overdue Tasks", {}]
                : [[...base, ["x_is_overdue", "=", true]], "Overdue Tasks", {}],
            subtasks: [subtaskDomain, "Subtasks", { subtask_action: true }],
        };
        const [domain, name, context] = filters[category] || filters.all;
        this.openTasks(domain, name, context);
    }

    onKpiSubtasksClick() {
        this.openTaskCategory("subtasks");
    }

    openProjectTimesheets() {
        const domain = this.state.data?.timesheet_domain || [["project_id", "=", this.state.selectedProjectId]];
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Project Timesheets by Person",
            res_model: "account.analytic.line",
            views: [[false, "list"], [false, "form"]],
            domain,
            context: { group_by: ["employee_id"] },
            target: "current",
        });
    }

    onKpiOverdueTasksClick() {
        this.openTaskCategory("overdue");
    }

    onKpiTotalProjectsClick() {
        this.openProjects([["x_project_type", "=", this.state.projectType]], "Projects");
    }

    async loadProjectsList() {
        try {
            const response = await fetch("/project_dashboard_v19c/projects_list", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { project_type: this.state.projectType } }),
            });
            const result = await response.json();
            if (result.error) {
                console.error("[Dashboard] Load projects error:", result.error);
                return;
            }
            this.state.projectsList = result.result;
        } catch (e) {
            console.error("[Dashboard] Load projects error:", e);
        }
    }

    async loadProjectDetail(projectId) {
        if (!projectId) return;
        this.state.loading = true;
        this.state.error = null;
        this.state.data = null;
        this.state.showAllPhases = false;
        try {
            const response = await fetch("/project_dashboard_v19c/project_detail", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { project_id: projectId, date_filter: this.state.dateFilter } }),
            });
            const result = await response.json();
            if (result.error) {
                this.state.error = result.error.data ? result.error.data.message : result.error.message;
                this.state.loading = false;
                return;
            }
            this.state.data = result.result;
            this.state.loading = false;
            await this._waitForDOM();
            await this._renderCharts();
        } catch (e) {
            console.error("[Dashboard] Load detail error:", e);
            this.state.error = e.message || "Unexpected error loading project detail.";
            this.state.loading = false;
        }
    }

    setDetailViewMode(mode) {
        this.state.detailViewMode = mode;
        if (mode === 'project') {
            this._waitForDOM().then(() => this._renderCharts());
        }
    }

    openEmployeeTasks(emp, condition = 'all') {
        const userId = emp.id || emp.user_id;
        const userName = emp.name || "Employee";
        const baseDomain = [["user_ids", "in", [userId]]];
        if (this.state.selectedProjectId && this.state.selectedProjectId !== 'all') {
            baseDomain.push(["project_id", "=", this.state.selectedProjectId]);
        } else if (this.state.projectType) {
            baseDomain.push(["project_id.x_project_type", "=", this.state.projectType]);
        }

        const conditionDomains = {
            all: baseDomain,
            active: [...baseDomain, ["stage_id.name", "!=", "Done"], ["state", "!=", "1_done"]],
            planning: [...baseDomain, "|", ["stage_id.name", "ilike", "plan"], ["stage_id.name", "ilike", "new"]],
            req_analysis: [...baseDomain, ["stage_id.name", "ilike", "requirement"]],
            in_dev: [...baseDomain, "|", ["stage_id.name", "ilike", "dev"], ["stage_id.name", "=", "In Progress"]],
            testing: [...baseDomain, "|", ["stage_id.name", "ilike", "test"], ["stage_id.name", "ilike", "review"]],
            completed: [...baseDomain, "|", ["stage_id.name", "=", "Done"], ["state", "=", "1_done"]],
            rework: [...baseDomain, ["stage_id.name", "ilike", "rework"]],
            overdue: [...baseDomain, ["x_is_overdue", "=", true]],
            on_hold: [...baseDomain, ["stage_id.name", "ilike", "hold"]],
            cancelled: [...baseDomain, "|", ["stage_id.name", "ilike", "cancel"], ["state", "=", "1_canceled"]],
        };

        const domain = conditionDomains[condition] || baseDomain;
        const title = `${userName} - ${condition.replace('_', ' ').toUpperCase()} Tasks`;
        this.openTasks(domain, title);
    }

    openEmployeeProjectTasks(emp, proj) {
        const userId = emp.id || emp.user_id;
        const userName = emp.name || "Employee";
        const domain = [["user_ids", "in", [userId]], ["project_id", "=", proj.id]];
        this.openTasks(domain, `${userName} - ${proj.name} Tasks`);
    }

    selectProjectFromTable(projectId) {
        this.state.selectedProjectId = projectId;
        this.state.detailViewMode = 'project';
        this.loadProjectDetail(projectId);
    }

    onProjectChange(ev) {
        const val = ev.target.value;
        const newProjectId = (val === 'all' || String(val).startsWith('emp_')) ? val : parseInt(val, 10);
        this.state.selectedProjectId = newProjectId;
        this.loadProjectDetail(newProjectId);
    }

    onDateFilterChange(ev) {
        this.state.dateFilter = ev.target.value;
        if (this.state.selectedProjectId) this.loadProjectDetail(this.state.selectedProjectId);
    }

    async setProjectType(type) {
        if (this.state.projectType !== type) {
            this.state.projectType = type;
            this.state.detailViewMode = (type === 'technical' || type === 'internal') ? 'employees' : 'project';
            this.state.selectedProjectId = null;
            this.state.data = null;
            await this.loadProjectsList();
            if (this.state.projectsList.length > 0) {
                this.state.selectedProjectId = this.state.projectsList[0].id;
                this.loadProjectDetail(this.state.selectedProjectId);
            }
        }
    }

    async onToggleMilestone(milestoneId) {
        try {
            const response = await fetch("/project_dashboard_v19c/toggle_milestone_reached", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { milestone_id: milestoneId } }),
            });
            const result = await response.json();
            if (result.result && result.result.success) {
                await this.loadProjectDetail(this.state.selectedProjectId);
            }
        } catch (e) {
            console.error("[Dashboard] Toggle milestone error:", e);
        }
    }

    async onToggleClientAction(actionId) {
        try {
            const response = await fetch("/project_dashboard_v19c/toggle_client_action", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Csrf-Token": (window.odoo && window.odoo.csrf_token) || "",
                },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { action_id: actionId } }),
            });
            const result = await response.json();
            if (result.result && result.result.success) {
                await this.loadProjectDetail(this.state.selectedProjectId);
            }
        } catch (e) {
            console.error("[Dashboard] Toggle client action error:", e);
        }
    }

    openTask(taskId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.task",
            res_id: taskId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openRiskIssue(riskId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "project.risk.issue",
            res_id: riskId,
            views: [[false, "form"]],
            target: "new",
        });
    }

    onAddRiskIssue() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "New Risk / Issue",
            res_model: "project.risk.issue",
            views: [[false, "form"]],
            target: "new",
            context: {
                default_project_id: this.state.selectedProjectId,
            },
        }, {
            onClose: () => {
                this.loadProjectDetail(this.state.selectedProjectId);
            },
        });
    }

    onAddClientAction() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "New Client Pending Action",
            res_model: "project.client.action",
            views: [[false, "form"]],
            target: "new",
            context: {
                default_project_id: this.state.selectedProjectId,
            },
        }, {
            onClose: () => {
                this.loadProjectDetail(this.state.selectedProjectId);
            },
        });
    }

    onBackClick() {
        const pType = this.state.projectType || window.sessionStorage?.getItem("pd_active_project_type") || "technical";
        this.action.doAction({
            type: "ir.actions.client",
            tag: "project_dashboard_v19c",
            params: { projectType: pType },
        }, { clearBreadcrumbs: true });
    }

    _waitForDOM() {
        return new Promise((resolve) => {
            requestAnimationFrame(() => {
                requestAnimationFrame(resolve);
            });
        });
    }

    _destroyCharts() {
        Object.values(this._charts).forEach((c) => c && c.destroy());
        this._charts = {};
    }

    async _renderCharts() {
        if (!this.state.data) return;
        try {
            await loadChartJs();
        } catch (e) {
            console.error("[Dashboard] Chart.js load failed:", e);
            return;
        }
        if (!window.Chart) return;

        this._destroyCharts();

        if (this.state.projectType === 'technical') {
            if (this.chartDetailProgressRef && this.chartDetailProgressRef.el) this._renderInternalDetailProgressChart();
            if (this.chartDetailTaskStageRef && this.chartDetailTaskStageRef.el) this._renderInternalDetailTaskStageChart();
            if (this.chartOverallPlanRef && this.chartOverallPlanRef.el) this._renderOverallPlanChart();
        } else {
            // internal and client both use the same chart layout
            this._renderClientDetailCharts();
        }
    }

    _renderOverallPlanChart() {
        const el = this.chartOverallPlanRef && this.chartOverallPlanRef.el;
        if (!el || !window.Chart) return;
        const planned = (this.state.data && this.state.data.project && this.state.data.project.total_tasks) || (this.state.data && this.state.data.kpis && this.state.data.kpis.total_tasks) || 0;
        const completed = (this.state.data && this.state.data.project && this.state.data.project.done_tasks) || (this.state.data && this.state.data.kpis && this.state.data.kpis.completed_tasks) || 0;
        const remaining = Math.max(0, planned - completed);
        this._charts.overallPlan = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: ["Completed", "Remaining"],
                datasets: [{
                    data: [completed, remaining],
                    backgroundColor: ["#22c55e", "#cbd5e1"],
                    hoverBackgroundColor: ["#16a34a", "#94a3b8"],
                    borderColor: "#ffffff",
                    borderWidth: 3,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "68%",
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements, chart) => {
                    const index = elements.length ? elements[0].index : chart?.legend?.lastActive?.index;
                    if (index === undefined) return;
                    if (index === 0) {
                        this.openCompletedTasks();
                    } else {
                        this.openRemainingTasks();
                    }
                },
                plugins: {
                    legend: {
                        position: "right",
                        labels: { usePointStyle: true, boxWidth: 10, padding: 14, font: { size: 12, weight: "500" } },
                        onClick: (_event, item) => {
                            if (item.index === 0) {
                                this.openCompletedTasks();
                            } else {
                                this.openRemainingTasks();
                            }
                        },
                    },
                    tooltip: {
                        callbacks: {
                            label: (context) => ` ${context.label}: ${context.raw} (click to view)`
                        }
                    },
                },
            },
        });
    }

    _renderInternalDetailProgressChart() {
        const el = this.chartDetailProgressRef.el;
        if (!el || !window.Chart) return;
        const pct = this.state.data.project.overall_progress || 0;
        this._charts.detailProgress = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: ["Completed (" + pct + "%)", "Remaining (" + (100 - pct) + "%)"],
                datasets: [{
                    data: [pct, Math.max(0, 100 - pct)],
                    backgroundColor: ["#3b82f6", "#e2e8f0"],
                    borderWidth: 2,
                    borderColor: "#fff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        position: "right",
                        labels: { boxWidth: 10, usePointStyle: true, pointStyle: "circle", font: { size: 12 } },
                    },
                },
                cutout: "70%",
            },
        });
    }

    _renderInternalDetailTaskStageChart() {
        const el = this.chartDetailTaskStageRef.el;
        if (!el || !window.Chart) return;
        const data = this.state.data.tasks_by_stage || [];
        this._charts.detailTaskStage = new window.Chart(el, {
            type: "doughnut",
            data: {
                labels: data.map((d) => d.label + "  " + d.count + " (" + d.pct + "%)"),
                datasets: [{
                    data: data.map((d) => d.count),
                    backgroundColor: data.map((_, index) => V2_PALETTE[index % V2_PALETTE.length]),
                    borderWidth: 2,
                    borderColor: "#fff",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                onHover: (_event, elements, chart) => {
                    chart.canvas.style.cursor = elements.length ? "pointer" : "default";
                },
                onClick: (_event, elements, chart) => {
                    const index = elements.length ? elements[0].index : chart?.legend?.lastActive?.index;
                    if (index === undefined) return;
                    const slice = data[index];
                    this.openStageTasks(slice);
                },
                plugins: {
                    legend: {
                        position: "right",
                        labels: { boxWidth: 10, usePointStyle: true, pointStyle: "circle", font: { size: 11 }, padding: 8 },
                        onClick: (_event, item) => {
                            const slice = data[item.index];
                            this.openStageTasks(slice);
                        },
                    },
                },
                cutout: "70%",
            },
        });
    }

    _renderClientDetailCharts() {
        const elStatus = this.chartTasksStatusRef.el;
        if (elStatus && window.Chart) {
            const data = this.state.data.tasks_by_status || [];
            this._charts.tasksStatus = new window.Chart(elStatus, {
                type: "bar",
                data: {
                    labels: data.map((d) => d.label),
                    datasets: [{
                        label: "Tasks",
                        data: data.map((d) => d.count),
                        backgroundColor: CHART_COLORS,
                        borderRadius: 4,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                },
            });
        }

        const elConsultant = this.chartTasksConsultantRef.el;
        if (elConsultant && window.Chart) {
            const data = this.state.data.tasks_by_consultant || [];
            this._charts.tasksConsultant = new window.Chart(elConsultant, {
                type: "bar",
                data: {
                    labels: data.map((d) => d.name),
                    datasets: [{
                        label: "Tasks",
                        data: data.map((d) => d.count),
                        backgroundColor: "#0d6efd",
                        borderRadius: 4,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                },
            });
        }

        const elWorkload = this.chartWorkloadRef.el;
        if (elWorkload && window.Chart) {
            const data = this.state.data.workload || [];
            this._charts.workload = new window.Chart(elWorkload, {
                type: "doughnut",
                data: {
                    labels: data.map((d) => d.label),
                    datasets: [{
                        data: data.map((d) => d.count),
                        backgroundColor: CHART_COLORS,
                        borderWidth: 2,
                        borderColor: "#fff",
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { position: "right", labels: { boxWidth: 10, font: { size: 10 } } } },
                    cutout: "60%",
                },
            });
        }
    }
}

registry.category("actions").add("project_detail_dashboard_v19c", ProjectDetailDashboard);

export class TeamWorkspacesHub extends Component {
    static template = "project_dashboard_v19c.TeamWorkspacesHub";

    setup() {
        this.action = useService("action");
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            workspaces: [],
            error: null,
        });
        onMounted(() => this.loadWorkspaces());
    }

    async loadWorkspaces() {
        this.state.loading = true;
        this.state.error = null;
        try {
            let data = null;
            try {
                data = await this.orm.call("project.project", "get_team_workspaces_data", []);
            } catch (ormErr) {
                console.warn("[Workspaces] ORM call failed, attempting HTTP route:", ormErr);
                try {
                    data = await rpc("/project_dashboard_v19c/team_workspaces_data", {});
                } catch (rpcErr) {
                    console.warn("[Workspaces] HTTP route failed:", rpcErr);
                    const msg = ormErr?.data?.message || ormErr?.message || rpcErr?.data?.message || rpcErr?.message || "Failed to load team workspaces.";
                    if (typeof msg === "string" && (msg.includes("<!DOCTYPE") || msg.includes("Unexpected token"))) {
                        throw new Error("Unable to load team workspaces. Please ensure the module is upgraded.");
                    }
                    throw new Error(msg);
                }
            }
            this.state.workspaces = data || [];
        } catch (e) {
            console.error("[Workspaces] Error loading workspaces:", e);
            let errMsg = e?.data?.message || e?.message || "Failed to load team workspaces.";
            if (typeof errMsg === "string" && (errMsg.includes("<!DOCTYPE") || errMsg.includes("Unexpected token"))) {
                errMsg = "Unable to load team workspaces. Please ensure the module is upgraded.";
            }
            this.state.error = errMsg;
        } finally {
            this.state.loading = false;
        }
    }

    openWorkspace(member) {
        if (!member) return;
        const projectIds = (member.owned_project_ids && member.owned_project_ids.length)
            ? member.owned_project_ids
            : (member.all_project_ids || []);

        // If the engineer has only 1 project, jump straight into its tasks board!
        if (projectIds.length === 1) {
            this.openProjectSDLC(projectIds[0], member.owned_projects?.[0]?.name || "Project");
            return;
        }

        const kanbanViewId = member.kanban_view_id || 612;
        const searchViewId = member.search_view_id || 603;

        this.action.doAction({
            type: "ir.actions.act_window",
            name: `${member.name}'s Projects`,
            res_model: "project.project",
            views: [
                [kanbanViewId, "kanban"],
                [false, "list"],
                [false, "form"],
            ],
            view_mode: "kanban,list,form",
            domain: [["id", "in", projectIds]],
            search_view_id: [searchViewId, "search"],
            context: {
                default_user_id: member.id,
                search_default_open: 1,
                display_milestone_deadline: true,
            },
            target: "current",
        });
    }

    openProjectSDLC(projectId, projectName) {
        const id = Number(projectId);
        if (!Number.isInteger(id) || id <= 0) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: `${projectName} — SDLC Task Board`,
            res_model: "project.task",
            views: [[false, "kanban"], [false, "list"], [false, "form"]],
            domain: [["project_id", "=", id]],
            context: {
                default_project_id: id,
                show_project_update: true,
                search_default_stage: 1,
                search_default_open_tasks: 1,
            },
            target: "current",
        });
    }

    openMemberTasks(member) {
        if (!member) return;
        const projectIds = (member.owned_project_ids && member.owned_project_ids.length)
            ? member.owned_project_ids
            : (member.all_project_ids || []);
        this.action.doAction({
            type: "ir.actions.act_window",
            name: `${member.name}'s SDLC Tasks`,
            res_model: "project.task",
            views: [[false, "kanban"], [false, "list"], [false, "form"]],
            domain: [["project_id", "in", projectIds]],
            context: {
                search_default_stage: 1,
                search_default_open_tasks: 1,
                default_project_id: projectIds.length ? projectIds[0] : false,
            },
            target: "current",
        });
    }

    onBackClick() {
        const pType = window.sessionStorage?.getItem("pd_active_project_type") || "technical";
        this.action.doAction({
            type: "ir.actions.client",
            tag: "project_dashboard_v19c",
            params: { projectType: pType },
            target: "current",
        });
    }
}

registry.category("actions").add("project_team_workspaces_hub", TeamWorkspacesHub);
