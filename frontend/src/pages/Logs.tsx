import { useState, useEffect, useRef } from 'react'
import { Search, Filter } from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useLogs } from '@/api/hooks'

const LOG_FILES = [
  { value: 'engine', label: 'Engine' },
  { value: 'supervisor', label: 'Supervisor' },
  { value: 'telegram', label: 'Telegram' },
  { value: 'trades', label: 'Trades' },
  { value: 'errors', label: 'Errors' },
  { value: 'performance', label: 'Performance' },
  { value: 'system', label: 'System' },
]

const LEVELS = ['INFO', 'WARNING', 'ERROR', 'CRITICAL'] as const
type Level = (typeof LEVELS)[number]

function levelClasses(level: string): string {
  switch (level.toUpperCase()) {
    case 'WARNING':
      return 'text-yellow-600'
    case 'ERROR':
      return 'text-red-600'
    case 'CRITICAL':
      return 'text-red-600 font-bold'
    default:
      return 'text-slate-300'
  }
}

function levelBadgeVariant(level: string): 'default' | 'secondary' | 'destructive' | 'outline' {
  switch (level.toUpperCase()) {
    case 'WARNING':
      return 'outline'
    case 'ERROR':
    case 'CRITICAL':
      return 'destructive'
    default:
      return 'secondary'
  }
}

export default function Logs() {
  const [logfile, setLogfile] = useState('engine')
  const [activeFilters, setActiveFilters] = useState<Set<Level>>(new Set())
  const [searchText, setSearchText] = useState('')
  const { data, isLoading } = useLogs(logfile, 100)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (scrollRef.current) {
      const viewport = scrollRef.current.querySelector('[data-slot="scroll-area-viewport"]')
      if (viewport) {
        viewport.scrollTop = viewport.scrollHeight
      }
    }
  }, [data])

  const toggleFilter = (level: Level) => {
    setActiveFilters((prev) => {
      const next = new Set(prev)
      if (next.has(level)) {
        next.delete(level)
      } else {
        next.add(level)
      }
      return next
    })
  }

  const filteredEntries = (data ?? []).filter((entry) => {
    const level = (String(entry.level ?? entry.levelname ?? '')).toUpperCase()
    if (activeFilters.size > 0 && !activeFilters.has(level as Level)) {
      return false
    }
    if (searchText) {
      const text = JSON.stringify(entry).toLowerCase()
      if (!text.includes(searchText.toLowerCase())) {
        return false
      }
    }
    return true
  })

  const formatEntry = (entry: Record<string, unknown>) => {
    const timestamp = String(entry.timestamp ?? entry.ts ?? entry.time ?? '')
    const level = String(entry.level ?? entry.levelname ?? 'INFO').toUpperCase()
    const message = String(entry.message ?? entry.msg ?? entry.event ?? '')
    const context = { ...entry }
    delete context.timestamp
    delete context.ts
    delete context.time
    delete context.level
    delete context.levelname
    delete context.message
    delete context.msg
    delete context.event

    const contextStr =
      Object.keys(context).length > 0 ? ` ${JSON.stringify(context)}` : ''

    return { timestamp, level, message, contextStr }
  }

  return (
    <>
      <Header title="Logs" />
      <div className="flex flex-col gap-4 p-6 h-[calc(100vh-4rem)]">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              <Filter className="h-4 w-4" />
              Filters
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap items-center gap-4">
              <Select value={logfile} onValueChange={setLogfile}>
                <SelectTrigger className="w-44">
                  <SelectValue placeholder="Select log file" />
                </SelectTrigger>
                <SelectContent>
                  {LOG_FILES.map((f) => (
                    <SelectItem key={f.value} value={f.value}>
                      {f.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <div className="flex gap-1">
                {LEVELS.map((level) => (
                  <Button
                    key={level}
                    size="sm"
                    variant={activeFilters.has(level) ? 'default' : 'outline'}
                    onClick={() => toggleFilter(level)}
                    className={
                      activeFilters.has(level)
                        ? level === 'WARNING'
                          ? 'bg-yellow-600 hover:bg-yellow-700'
                          : level === 'ERROR' || level === 'CRITICAL'
                            ? 'bg-red-600 hover:bg-red-700'
                            : ''
                        : ''
                    }
                  >
                    {level}
                  </Button>
                ))}
              </div>

              <div className="relative flex-1 min-w-[200px]">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
                <Input
                  placeholder="Search logs..."
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  className="pl-9"
                />
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="flex-1 min-h-0">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium">
              {logfile} — {filteredEntries.length} entries
            </CardTitle>
          </CardHeader>
          <CardContent className="h-[calc(100%-3rem)]">
            <ScrollArea ref={scrollRef} className="h-full rounded border bg-slate-950 p-4">
              {isLoading ? (
                <p className="text-xs text-slate-400">Loading logs...</p>
              ) : filteredEntries.length === 0 ? (
                <p className="text-xs text-slate-400">No log entries match filters.</p>
              ) : (
                <div className="space-y-0.5 font-mono text-xs leading-relaxed">
                  {filteredEntries.map((entry, i) => {
                    const { timestamp, level, message, contextStr } = formatEntry(entry)
                    return (
                      <div key={i} className={levelClasses(level)}>
                        <span className="text-slate-500">[{timestamp}]</span>{' '}
                        <Badge
                          variant={levelBadgeVariant(level)}
                          className={`text-[10px] px-1 py-0 ${
                            level === 'WARNING'
                              ? 'border-yellow-600 text-yellow-600'
                              : ''
                          }`}
                        >
                          {level}
                        </Badge>{' '}
                        <span className="text-slate-200">{message}</span>
                        {contextStr && (
                          <span className="text-slate-500">{contextStr}</span>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </ScrollArea>
          </CardContent>
        </Card>
      </div>
    </>
  )
}
