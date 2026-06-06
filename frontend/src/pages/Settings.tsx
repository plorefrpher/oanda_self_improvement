import { Settings2, SlidersHorizontal } from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useConfig, useThresholds } from '@/api/hooks'

function JsonBlock({ data, isLoading }: { data: unknown; isLoading: boolean }) {
  if (isLoading) {
    return <p className="text-sm text-slate-500">Loading...</p>
  }

  if (!data) {
    return <p className="text-sm text-slate-500">No data available.</p>
  }

  return (
    <pre className="overflow-auto rounded-lg border bg-slate-950 p-4 text-sm text-slate-300 font-mono leading-relaxed">
      <code>{JSON.stringify(data, null, 2)}</code>
    </pre>
  )
}

export default function Settings() {
  const { data: config, isLoading: configLoading } = useConfig()
  const { data: thresholds, isLoading: thresholdsLoading } = useThresholds()

  return (
    <>
      <Header title="Settings" />
      <div className="p-6">
        <Tabs defaultValue="settings">
          <TabsList>
            <TabsTrigger value="settings" className="flex items-center gap-1.5">
              <Settings2 className="h-4 w-4" />
              Settings
            </TabsTrigger>
            <TabsTrigger value="thresholds" className="flex items-center gap-1.5">
              <SlidersHorizontal className="h-4 w-4" />
              Thresholds
            </TabsTrigger>
          </TabsList>

          <TabsContent value="settings" className="mt-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium flex items-center gap-2">
                  <Settings2 className="h-4 w-4 text-slate-500" />
                  Configuration (Read-Only)
                </CardTitle>
              </CardHeader>
              <CardContent>
                <JsonBlock data={config} isLoading={configLoading} />
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="thresholds" className="mt-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium flex items-center gap-2">
                  <SlidersHorizontal className="h-4 w-4 text-slate-500" />
                  Thresholds (Read-Only)
                </CardTitle>
              </CardHeader>
              <CardContent>
                <JsonBlock data={thresholds} isLoading={thresholdsLoading} />
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </>
  )
}
