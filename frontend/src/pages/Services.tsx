import { useState } from 'react'
import { Play, Square, RotateCcw, Server, Clock, Zap } from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useServices, useServiceAction } from '@/api/hooks'

function statusColor(state: string): string {
  if (state === 'active') return 'bg-emerald-600 hover:bg-emerald-700'
  if (state === 'failed') return 'bg-red-600 hover:bg-red-700'
  return 'bg-slate-400 hover:bg-slate-500'
}

function statusVariant(state: string): 'default' | 'destructive' | 'secondary' {
  if (state === 'active') return 'default'
  if (state === 'failed') return 'destructive'
  return 'secondary'
}

export default function Services() {
  const { data: services, isLoading } = useServices()
  const serviceAction = useServiceAction()
  const [confirmDialog, setConfirmDialog] = useState<{
    open: boolean
    name: string
    action: string
    displayName: string
  }>({ open: false, name: '', action: '', displayName: '' })
  const handleAction = (name: string, action: string) => {
    serviceAction.mutate({ name, action })
    setConfirmDialog({ open: false, name: '', action: '', displayName: '' })
  }

  const openConfirm = (name: string, action: string, displayName: string) => {
    setConfirmDialog({ open: true, name, action, displayName })
  }

  return (
    <>
      <Header title="Services" />
      <div className="p-6">
        {isLoading ? (
          <p className="text-sm text-slate-500">Loading services...</p>
        ) : !services || services.length === 0 ? (
          <p className="text-sm text-slate-500">No services found.</p>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {services.map((svc) => (
              <Card key={svc.name}>
                <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                  <CardTitle className="text-sm font-medium flex items-center gap-2">
                    <Server className="h-4 w-4 text-slate-500" />
                    {svc.display_name}
                  </CardTitle>
                  <Badge
                    variant={statusVariant(svc.active_state)}
                    className={statusColor(svc.active_state)}
                  >
                    {svc.sub_state === 'scheduled' ? 'scheduled' : svc.active_state}
                  </Badge>
                </CardHeader>
                <CardContent>
                  <div className="space-y-2 text-sm text-slate-600">
                    <div className="flex justify-between">
                      <span>Sub-state</span>
                      <span className="font-mono">{svc.sub_state}</span>
                    </div>
                    <div className="flex justify-between">
                      <span>Uptime</span>
                      <span className="font-mono">{svc.uptime ?? '--'}</span>
                    </div>
                    {svc.pid && (
                      <div className="flex justify-between">
                        <span>PID</span>
                        <span className="font-mono">{svc.pid}</span>
                      </div>
                    )}
                    {svc.schedule && (
                      <div className="flex justify-between">
                        <span className="flex items-center gap-1"><Clock className="h-3 w-3" /> Schedule</span>
                        <span className="font-mono">{svc.schedule}</span>
                      </div>
                    )}
                    {svc.last_run_at && (
                      <div className="flex justify-between">
                        <span>Last run</span>
                        <span className="font-mono text-xs">{new Date(svc.last_run_at).toLocaleTimeString()}</span>
                      </div>
                    )}
                  </div>

                  <div className="mt-4 flex gap-2">
                    {svc.schedule ? (
                      <>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => handleAction(svc.name, 'run')}
                          disabled={serviceAction.isPending || svc.sub_state === 'running'}
                        >
                          <Zap className="mr-1 h-3 w-3" />
                          Run Now
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => openConfirm(svc.name, 'stop', svc.display_name)}
                          disabled={serviceAction.isPending || svc.active_state === 'inactive'}
                        >
                          <Square className="mr-1 h-3 w-3" />
                          Disable
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => handleAction(svc.name, 'start')}
                          disabled={serviceAction.isPending || svc.active_state === 'active'}
                        >
                          <Play className="mr-1 h-3 w-3" />
                          Start
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => openConfirm(svc.name, 'stop', svc.display_name)}
                          disabled={serviceAction.isPending || svc.active_state === 'inactive'}
                        >
                          <Square className="mr-1 h-3 w-3" />
                          Stop
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => openConfirm(svc.name, 'restart', svc.display_name)}
                          disabled={serviceAction.isPending}
                        >
                          <RotateCcw className="mr-1 h-3 w-3" />
                          Restart
                        </Button>
                      </>
                    )}
                  </div>

                  {svc.started_at && (
                    <p className="mt-2 text-xs text-slate-400">
                      Started: {new Date(svc.started_at).toLocaleString()}
                    </p>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </div>

      <Dialog
        open={confirmDialog.open}
        onOpenChange={(open) =>
          setConfirmDialog((prev) => ({ ...prev, open }))
        }
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Confirm {confirmDialog.action}</DialogTitle>
            <DialogDescription>
              Are you sure you want to {confirmDialog.action}{' '}
              <span className="font-semibold">{confirmDialog.displayName}</span>?
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() =>
                setConfirmDialog({ open: false, name: '', action: '', displayName: '' })
              }
            >
              Cancel
            </Button>
            <Button
              variant={confirmDialog.action === 'stop' ? 'destructive' : 'default'}
              onClick={() => handleAction(confirmDialog.name, confirmDialog.action)}
              disabled={serviceAction.isPending}
            >
              {confirmDialog.action === 'stop' ? 'Stop' : 'Restart'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
