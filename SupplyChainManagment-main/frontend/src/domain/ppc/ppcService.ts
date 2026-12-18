import { apiClient } from '@/services/api/client';

export const ppcService = {
  getDashboard: (plant = '') =>
    apiClient.get<any>(`/ppc/dashboard${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  getRequirements: (plant = '', q = '', status = 'ALL') =>
    apiClient.get<{ items: any[]; total: number }>(
      `/ppc/requirements?plant=${encodeURIComponent(plant)}&q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}`,
    ),

  acceptRequirement: (requirementId: string) =>
    apiClient.post<{ ok: boolean; plan: any }>(`/ppc/requirements/${encodeURIComponent(requirementId)}/accept`, {}),

  runPlanningAgent: (requirementId: string, plant = '') =>
    apiClient.post<{ ok: boolean; execution: any }>('/ppc/planning/run-agent', { requirementId, plant }),

  saveDraftPlan: (payload: any) =>
    apiClient.post<{ ok: boolean; plan: any }>('/ppc/plans/save-draft', payload),

  submitPlan: (payload: any) =>
    apiClient.post<{ ok: boolean; plan: any; productionOrder: any; schedule: any; workflow?: any }>('/ppc/plans/submit', payload),

  getSchedule: (plant = '', line = '', priority = 'ALL') =>
    apiClient.get<{ items: any[]; workCenters: any[] }>(
      `/ppc/schedule?plant=${encodeURIComponent(plant)}&line=${encodeURIComponent(line)}&priority=${encodeURIComponent(priority)}`,
    ),

  rescheduleTask: (payload: { scheduleId: string; newStartDate: string; newEndDate: string; newLine?: string }) =>
    apiClient.post<{ ok: boolean; schedule: any; conflicts: string[] }>('/ppc/schedule/reschedule', payload),

  getCapacity: (plant = '') =>
    apiClient.get<{ kpis: any; items: any[] }>(`/ppc/capacity${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  getMaterialReadiness: (plant = '') =>
    apiClient.get<{ items: any[] }>(`/ppc/material-readiness${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  requestReplenishment: (orderId: string) =>
    apiClient.post<{ ok: boolean }>('/ppc/material-readiness/request-replenishment', { orderId }),

  getOrders: (plant = '') =>
    apiClient.get<{ items: any[] }>(`/ppc/orders${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  getMonitoring: (plant = '') =>
    apiClient.get<{ kpis: any; items: any[] }>(`/ppc/monitoring${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  getExceptions: (plant = '') =>
    apiClient.get<{ items: any[] }>(`/ppc/exceptions${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  runReschedulingAgent: (orderId: string) =>
    apiClient.post<any>('/ppc/exceptions/run-rescheduling-agent', { orderId }),

  submitScheduleChange: (exceptionId: string) =>
    apiClient.post<{ ok: boolean; status: string }>(`/ppc/exceptions/${encodeURIComponent(exceptionId)}/submit-change`, {}),

  getReports: (plant = '') =>
    apiClient.get<any>(`/ppc/reports${plant ? `?plant=${encodeURIComponent(plant)}` : ''}`),

  getNotifications: () =>
    apiClient.get<{ items: any[] }>('/ppc/notifications'),

  markNotificationRead: (id: string) =>
    apiClient.post<{ ok: boolean }>(`/ppc/notifications/${encodeURIComponent(id)}/read`, {}),
};
