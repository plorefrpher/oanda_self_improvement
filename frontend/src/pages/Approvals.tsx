import { useState } from 'react'
import { CheckCircle, XCircle, Clock, ArrowRight, ShieldCheck } from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Separator } from '@/components/ui/separator'
import { useApprovals, useResolveApproval } from '@/api/hooks'
import type { ApprovalRequest } from '@/types'

function formatDate(dateStr: string | null): string {
  if (!dateStr) return '--'
  return new Date(dateStr).toLocaleString()
}

function parseContext(contextJson: Record<string, unknown> | null): Record<string, unknown> | null {
  if (!contextJson) return null
  // JSONB columns return objects directly from the API
  if (typeof contextJson === 'object') return contextJson
  try {
    return JSON.parse(contextJson as unknown as string)
  } catch {
    return null
  }
}

export default function Approvals() {
  const { data: pending, isLoading: pendingLoading } = useApprovals('pending')
  const { data: approved } = useApprovals('approved')
  const { data: rejected } = useApprovals('rejected')
  const resolveApproval = useResolveApproval()
  const [processingId, setProcessingId] = useState<number | null>(null)

  const handleResolve = (id: number, action: string) => {
    setProcessingId(id)
    resolveApproval.mutate(
      { id, action },
      { onSettled: () => setProcessingId(null) }
    )
  }

  const history = [
    ...(approved ?? []),
    ...(rejected ?? []),
  ].sort((a, b) => {
    const ta = a.resolved_at ? new Date(a.resolved_at).getTime() : 0
    const tb = b.resolved_at ? new Date(b.resolved_at).getTime() : 0
    return tb - ta
  })

  return (
    <>
      <Header title="Approvals" />
      <div className="space-y-6 p-6">
        <div>
          <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold text-slate-900">
            <Clock className="h-5 w-5 text-amber-500" />
            Pending Approvals
            {pending && pending.length > 0 && (
              <Badge className="bg-amber-500 hover:bg-amber-600">{pending.length}</Badge>
            )}
          </h2>

          {pendingLoading ? (
            <p className="text-sm text-slate-500">Loading...</p>
          ) : !pending || pending.length === 0 ? (
            <Card>
              <CardContent className="py-8 text-center text-sm text-slate-500">
                <ShieldCheck className="mx-auto mb-2 h-8 w-8 text-slate-300" />
                No pending approvals. All clear.
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {pending.map((item) => (
                <PendingCard
                  key={item.id}
                  item={item}
                  onResolve={handleResolve}
                  isProcessing={processingId === item.id}
                />
              ))}
            </div>
          )}
        </div>

        <Separator />

        <div>
          <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold text-slate-900">
            <CheckCircle className="h-5 w-5 text-slate-400" />
            History
          </h2>

          {history.length === 0 ? (
            <p className="text-sm text-slate-500">No resolved approvals yet.</p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
              {history.map((item) => (
                <HistoryCard key={item.id} item={item} />
              ))}
            </div>
          )}
        </div>
      </div>
    </>
  )
}

function PendingCard({
  item,
  onResolve,
  isProcessing,
}: {
  item: ApprovalRequest
  onResolve: (id: number, action: string) => void
  isProcessing: boolean
}) {
  const context = parseContext(item.context_json)

  return (
    <Card className="border-amber-200 bg-amber-50/30">
      <CardHeader className="pb-2">
        <CardTitle className="text-sm font-medium flex items-center justify-between">
          <span>{item.action_type.replace(/_/g, ' ').toUpperCase()}</span>
          <Badge variant="outline" className="border-amber-400 text-amber-700">
            Pending
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="text-sm">
          <p className="font-medium text-slate-900">{item.strategy_name}</p>
          {item.from_stage && item.to_stage && (
            <p className="mt-1 flex items-center gap-1 text-slate-600">
              <Badge variant="secondary" className="text-xs">
                {item.from_stage}
              </Badge>
              <ArrowRight className="h-3 w-3" />
              <Badge variant="secondary" className="text-xs">
                {item.to_stage}
              </Badge>
            </p>
          )}
        </div>

        {context && Object.keys(context).length > 0 && (
          <div className="rounded bg-slate-100 p-2">
            <p className="mb-1 text-xs font-medium text-slate-500 uppercase">Metrics</p>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-slate-700">
              {Object.entries(context).map(([key, value]) => (
                <div key={key} className="flex justify-between">
                  <span className="text-slate-500">{key}:</span>
                  <span className="font-mono">
                    {typeof value === 'number' ? value.toFixed(4) : String(value)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        <p className="text-xs text-slate-400">
          Created: {formatDate(item.created_at)}
        </p>

        <div className="flex gap-2 pt-1">
          <Button
            size="sm"
            className="flex-1 bg-emerald-600 hover:bg-emerald-700"
            onClick={() => onResolve(item.id, 'approve')}
            disabled={isProcessing}
          >
            <CheckCircle className="mr-1 h-3 w-3" />
            Approve
          </Button>
          <Button
            size="sm"
            variant="destructive"
            className="flex-1"
            onClick={() => onResolve(item.id, 'reject')}
            disabled={isProcessing}
          >
            <XCircle className="mr-1 h-3 w-3" />
            Reject
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

function HistoryCard({ item }: { item: ApprovalRequest }) {
  const isApproved = item.status === 'approved'

  return (
    <Card className="opacity-80">
      <CardHeader className="pb-2">
        <CardTitle className="text-sm font-medium flex items-center justify-between">
          <span className="text-slate-600">
            {item.action_type.replace(/_/g, ' ')}
          </span>
          <Badge
            variant={isApproved ? 'default' : 'destructive'}
            className={isApproved ? 'bg-emerald-600' : ''}
          >
            {item.status}
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-1 text-xs text-slate-500">
        <p className="font-medium text-slate-700">{item.strategy_name}</p>
        {item.from_stage && item.to_stage && (
          <p>
            {item.from_stage} → {item.to_stage}
          </p>
        )}
        {item.resolved_by && <p>By: {item.resolved_by}</p>}
        <p>Resolved: {formatDate(item.resolved_at)}</p>
      </CardContent>
    </Card>
  )
}
