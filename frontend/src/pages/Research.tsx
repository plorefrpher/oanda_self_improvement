import { useState } from 'react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useResearchQueue, useAddResearch } from '@/api/hooks'

const priorityColor = (p: number): string => {
  if (p >= 8) return 'bg-red-600 text-white hover:bg-red-700'
  if (p >= 5) return 'bg-amber-500 text-white hover:bg-amber-600'
  return 'bg-slate-500 text-white hover:bg-slate-600'
}

const statusVariant = (
  s: string
): 'default' | 'secondary' | 'destructive' | 'outline' => {
  switch (s) {
    case 'pending':
      return 'outline'
    case 'in_progress':
      return 'default'
    case 'completed':
      return 'secondary'
    case 'abandoned':
      return 'destructive'
    default:
      return 'outline'
  }
}

export default function Research() {
  const { data, isLoading } = useResearchQueue()
  const addResearch = useAddResearch()

  const [newDirection, setNewDirection] = useState('')
  const [newPriority, setNewPriority] = useState('5')
  const [newFamily, setNewFamily] = useState('trend_following')

  const queue = (data as Record<string, unknown>)?.research_queue as Record<string, Array<Record<string, unknown>>> | undefined
  const activeItems = [
    ...(queue?.pending ?? []),
    ...(queue?.in_progress ?? []),
  ] as Array<{ id: number; direction: string; priority: number; status: string; strategy_family: string | null; created_at: string; completed_at: string | null; result_notes: string | null }>
  const completedItems = [
    ...(queue?.completed ?? []),
    ...(queue?.abandoned ?? []),
  ] as typeof activeItems

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!newDirection.trim()) return
    addResearch.mutate(
      {
        direction: newDirection.trim(),
        priority: parseInt(newPriority, 10),
        family: newFamily,
      },
      {
        onSuccess: () => {
          setNewDirection('')
          setNewPriority('5')
          setNewFamily('trend_following')
        },
      }
    )
  }

  return (
    <>
      <Header title="Research" />
      <div className="space-y-6 p-6">
        {/* Add Research Form */}
        <Card>
          <CardHeader>
            <CardTitle>Add Research</CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit} className="flex flex-wrap items-end gap-3">
              <div className="flex-1 space-y-1">
                <label className="text-xs font-medium text-slate-500">Direction</label>
                <Input
                  placeholder="Research direction / hypothesis..."
                  value={newDirection}
                  onChange={(e) => setNewDirection(e.target.value)}
                  className="min-w-[240px]"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Priority</label>
                <Select value={newPriority} onValueChange={setNewPriority}>
                  <SelectTrigger className="w-20">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => (
                      <SelectItem key={n} value={String(n)}>
                        {n}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Family</label>
                <Select value={newFamily} onValueChange={setNewFamily}>
                  <SelectTrigger className="w-44">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="trend_following">Trend Following</SelectItem>
                    <SelectItem value="mean_reversion">Mean Reversion</SelectItem>
                    <SelectItem value="breakout">Breakout</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <Button type="submit" disabled={addResearch.isPending || !newDirection.trim()}>
                {addResearch.isPending ? 'Adding...' : 'Add'}
              </Button>
            </form>
          </CardContent>
        </Card>

        {/* Active Queue */}
        <Card>
          <CardHeader>
            <CardTitle>
              Active Queue{' '}
              <Badge variant="outline" className="ml-2">
                {activeItems.length}
              </Badge>
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">Loading research queue...</p>
              </div>
            ) : activeItems.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">No active research items</p>
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Direction</TableHead>
                    <TableHead className="w-20">Priority</TableHead>
                    <TableHead className="w-28">Status</TableHead>
                    <TableHead>Family</TableHead>
                    <TableHead>Created</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {activeItems.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell className="max-w-md">{item.direction}</TableCell>
                      <TableCell>
                        <Badge className={priorityColor(item.priority)}>
                          {item.priority}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(item.status)}>
                          {item.status.replace('_', ' ')}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-sm text-slate-600">
                        {item.strategy_family ?? '-'}
                      </TableCell>
                      <TableCell className="text-xs text-slate-600">
                        {item.created_at ? new Date(item.created_at).toLocaleString() : '-'}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        {/* Completed */}
        <Card>
          <CardHeader>
            <CardTitle>
              Completed{' '}
              <Badge variant="outline" className="ml-2">
                {completedItems.length}
              </Badge>
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">Loading...</p>
              </div>
            ) : completedItems.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">No completed research items</p>
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Direction</TableHead>
                    <TableHead className="w-20">Priority</TableHead>
                    <TableHead className="w-28">Status</TableHead>
                    <TableHead>Family</TableHead>
                    <TableHead>Created</TableHead>
                    <TableHead>Completed</TableHead>
                    <TableHead>Result Notes</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {completedItems.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell className="max-w-md">{item.direction}</TableCell>
                      <TableCell>
                        <Badge className={priorityColor(item.priority)}>
                          {item.priority}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(item.status)}>
                          {item.status.replace('_', ' ')}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-sm text-slate-600">
                        {item.strategy_family ?? '-'}
                      </TableCell>
                      <TableCell className="text-xs text-slate-600">
                        {item.created_at ? new Date(item.created_at).toLocaleString() : '-'}
                      </TableCell>
                      <TableCell className="text-xs text-slate-600">
                        {item.completed_at
                          ? new Date(item.completed_at).toLocaleString()
                          : '-'}
                      </TableCell>
                      <TableCell className="max-w-xs truncate text-sm text-slate-600">
                        {item.result_notes ?? '-'}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  )
}
