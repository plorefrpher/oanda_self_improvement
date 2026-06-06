import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPost } from './client';
import type {
  AccountSummary,
  Position,
  OpenTrade,
  Strategy,
  StrategyVersion,
  PairBreakdown,
  Trade,
  PerformanceRecord,
  PerformanceSummary,
  ResearchItem,
  RiskMetrics,
  ServiceStatus,
  Notification,
  ApprovalRequest,
  TradingStatus,
} from '../types';

export function useAccountSummary() {
  return useQuery({
    queryKey: ['account-summary'],
    queryFn: () => apiGet<AccountSummary>('/api/account/summary'),
    refetchInterval: 15000,
  });
}

export function usePositions() {
  return useQuery({
    queryKey: ['positions'],
    queryFn: () => apiGet<{ positions: Position[] }>('/api/account/positions'),
    refetchInterval: 15000,
  });
}

export function useOpenTrades() {
  return useQuery({
    queryKey: ['open-trades'],
    queryFn: () => apiGet<{ trades: OpenTrade[] }>('/api/account/trades'),
    refetchInterval: 15000,
  });
}

export function useStrategies() {
  return useQuery({
    queryKey: ['strategies'],
    queryFn: () => apiGet<Strategy[]>('/api/strategies'),
  });
}

export function useStrategy(id: number) {
  return useQuery({
    queryKey: ['strategy', id],
    queryFn: () => apiGet<Record<string, unknown>>(`/api/strategies/${id}`),
    enabled: id > 0,
  });
}

export function usePromoteStrategy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      toStage,
      evidence,
    }: {
      id: number;
      toStage: string;
      evidence?: Record<string, unknown>;
    }) => apiPost(`/api/strategies/${id}/promote`, { to_stage: toStage, evidence }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['strategies'] });
    },
  });
}

export function useRetireStrategy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, reason }: { id: number; reason: string }) =>
      apiPost(`/api/strategies/${id}/retire`, { reason }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['strategies'] });
    },
  });
}

export function useTrades(params?: Record<string, string>) {
  const search = params ? '?' + new URLSearchParams(params).toString() : '';
  return useQuery({
    queryKey: ['trades', params],
    queryFn: () => apiGet<{ trades: Trade[]; count: number }>(`/api/trades${search}`),
  });
}

export function useTradesToday() {
  return useQuery({
    queryKey: ['trades-today'],
    queryFn: () => apiGet<{ trades: Trade[]; count: number }>('/api/trades/today'),
  });
}

export function usePerformanceDaily(params?: Record<string, string>) {
  const search = params ? '?' + new URLSearchParams(params).toString() : '';
  return useQuery({
    queryKey: ['performance-daily', params],
    queryFn: () => apiGet<PerformanceRecord[]>(`/api/performance/daily${search}`),
  });
}

export function usePerformanceSummary(period?: string) {
  const search = period ? `?period=${period}` : '';
  return useQuery({
    queryKey: ['performance-summary', period],
    queryFn: () => apiGet<PerformanceSummary>(`/api/performance/summary${search}`),
  });
}

export function useResearchQueue() {
  return useQuery({
    queryKey: ['research-queue'],
    queryFn: () => apiGet<{ items: ResearchItem[]; count: number }>('/api/research/queue'),
  });
}

export function useAddResearch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: { direction: string; priority: number; family?: string }) =>
      apiPost('/api/research/add', data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['research-queue'] });
    },
  });
}

export function useRiskMetrics() {
  return useQuery({
    queryKey: ['risk-metrics'],
    queryFn: () => apiGet<RiskMetrics>('/api/risk/metrics'),
    refetchInterval: 30000,
  });
}

export function usePairs() {
  return useQuery({
    queryKey: ['pairs'],
    queryFn: () => apiGet<Record<string, unknown>>('/api/pairs'),
    staleTime: 300000,
  });
}

export function useTradingStatus() {
  return useQuery({
    queryKey: ['trading-status'],
    queryFn: () => apiGet<TradingStatus>('/api/trading/status'),
    refetchInterval: 10000,
  });
}

export function usePauseTrading() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<TradingStatus>('/api/trading/pause'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['trading-status'] });
    },
  });
}

export function useResumeTrading() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<TradingStatus>('/api/trading/resume'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['trading-status'] });
    },
  });
}

export function useServices() {
  return useQuery({
    queryKey: ['services'],
    queryFn: () => apiGet<ServiceStatus[]>('/api/services'),
    refetchInterval: 30000,
  });
}

export function useServiceAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ name, action }: { name: string; action: string }) =>
      apiPost(`/api/services/${name}/${action}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['services'] });
    },
  });
}

export function useServiceJournal(name: string) {
  return useQuery({
    queryKey: ['service-journal', name],
    queryFn: () => apiGet<{ lines: string[] }>(`/api/services/${name}/journal`),
    enabled: !!name,
  });
}

export function useLogs(logfile: string, lines = 100) {
  return useQuery({
    queryKey: ['logs', logfile, lines],
    queryFn: () =>
      apiGet<Record<string, unknown>[]>(
        `/api/logs/${logfile}?lines=${lines}`
      ),
    refetchInterval: 10000,
  });
}

export function useNotifications(limit = 50) {
  return useQuery({
    queryKey: ['notifications', limit],
    queryFn: () => apiGet<Notification[]>(`/api/notifications?limit=${limit}`),
    refetchInterval: 10000,
  });
}

export function useUnreadCount() {
  return useQuery({
    queryKey: ['unread-count'],
    queryFn: () => apiGet<{ count: number }>('/api/notifications/unread/count'),
    refetchInterval: 10000,
  });
}

export function useMarkRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => apiPost(`/api/notifications/${id}/read`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] });
      qc.invalidateQueries({ queryKey: ['unread-count'] });
    },
  });
}

export function useMarkAllRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost('/api/notifications/read-all'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] });
      qc.invalidateQueries({ queryKey: ['unread-count'] });
    },
  });
}

export function useApprovals(status = 'pending') {
  return useQuery({
    queryKey: ['approvals', status],
    queryFn: () => apiGet<ApprovalRequest[]>(`/api/approvals?status=${status}`),
    refetchInterval: 15000,
  });
}

export function useResolveApproval() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: number; action: string }) =>
      apiPost(`/api/approvals/${id}/resolve`, { action }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['approvals'] });
      qc.invalidateQueries({ queryKey: ['strategies'] });
    },
  });
}

export function useConfig() {
  return useQuery({
    queryKey: ['config-settings'],
    queryFn: () => apiGet<Record<string, unknown>>('/api/config/settings'),
    staleTime: 300000,
  });
}

export function useThresholds() {
  return useQuery({
    queryKey: ['config-thresholds'],
    queryFn: () => apiGet<Record<string, unknown>>('/api/config/thresholds'),
    staleTime: 300000,
  });
}

export function usePairBreakdown(strategyId: number) {
  return useQuery({
    queryKey: ['strategy-pairs', strategyId],
    queryFn: () => apiGet<PairBreakdown[]>(`/api/strategies/${strategyId}/pair-breakdown`),
    enabled: strategyId > 0,
  });
}

export function useStrategyVersions(strategyId: number) {
  return useQuery({
    queryKey: ['strategy-versions', strategyId],
    queryFn: () => apiGet<StrategyVersion[]>(`/api/strategies/${strategyId}/versions`),
    enabled: strategyId > 0,
  });
}

export function useReviveStrategy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (strategyId: number) =>
      apiPost(`/api/strategies/${strategyId}/revive`, {}),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['strategies'] });
    },
  });
}
