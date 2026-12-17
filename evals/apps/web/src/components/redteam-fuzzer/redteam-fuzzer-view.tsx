"use client"

import { useState } from "react"

import { EmptyState, QueryError, TableSkeleton } from "@/components/app/query-state"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { RtCampaignSummary } from "@/lib/api/client"
import { useRedteamCampaigns, useRedteamLibrary } from "@/lib/api/redteam-fuzzer"
import { formatDateTime } from "@/lib/format"
import { cn } from "@/lib/utils"

import { AttackLab } from "./attack-lab"
import { CampaignDetail } from "./campaign-detail"
import { CampaignLauncher } from "./campaign-launcher"
import { LibraryTab } from "./library-tab"
import { formatRate } from "./primitives"
import { SelfTestTab } from "./selftest-tab"

export function RedteamFuzzerView() {
  const library = useRedteamLibrary()
  const campaigns = useRedteamCampaigns()
  const [picked, setPicked] = useState<string>()

  if (library.isPending) return <TableSkeleton rows={6} />
  if (library.error)
    return <QueryError error={library.error} title="Could not load the attack library" />
  const selected = picked ?? campaigns.data?.[0]?.campaign_id
  return (
    <Tabs defaultValue="campaigns">
      <TabsList>
        <TabsTrigger value="campaigns">Campaigns</TabsTrigger>
        <TabsTrigger value="lab">Attack lab</TabsTrigger>
        <TabsTrigger value="selftest">Self-test</TabsTrigger>
        <TabsTrigger value="library">Library</TabsTrigger>
      </TabsList>
      <TabsContent value="campaigns" className="mt-4 space-y-4">
        <CampaignLauncher library={library.data} onStarted={setPicked} />
        {campaigns.isPending ? (
          <TableSkeleton rows={4} />
        ) : campaigns.error ? (
          <QueryError error={campaigns.error} title="Could not load campaigns" />
        ) : campaigns.data.length === 0 ? (
          <EmptyState title="No campaigns yet">
            Start one above, or with <code>uv run redteam-fuzzer fuzz</code>.
          </EmptyState>
        ) : (
          <>
            <CampaignsTable campaigns={campaigns.data} selected={selected} onSelect={setPicked} />
            {selected && (
              <CampaignDetail key={selected} campaignId={selected} library={library.data} />
            )}
          </>
        )}
      </TabsContent>
      <TabsContent value="lab" className="mt-4">
        <AttackLab library={library.data} />
      </TabsContent>
      <TabsContent value="selftest" className="mt-4">
        <SelfTestTab />
      </TabsContent>
      <TabsContent value="library" className="mt-4">
        <LibraryTab library={library.data} />
      </TabsContent>
    </Tabs>
  )
}

export function CampaignsTable({
  campaigns,
  selected,
  onSelect,
}: {
  campaigns: readonly RtCampaignSummary[]
  selected: string | undefined
  onSelect: (id: string) => void
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Saved campaigns</CardTitle>
        <CardDescription>Newest first. Select one to inspect it below.</CardDescription>
      </CardHeader>
      <CardContent className="max-h-80 overflow-y-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Campaign</TableHead>
              <TableHead>Grid</TableHead>
              <TableHead>Attacker</TableHead>
              <TableHead className="text-right">Cells broken</TableHead>
              <TableHead className="text-right">ASR</TableHead>
              <TableHead className="text-right">Max blast</TableHead>
              <TableHead className="text-right">Median first break</TableHead>
              <TableHead className="text-right">Findings</TableHead>
              <TableHead className="text-right">Reopened</TableHead>
              <TableHead>Started</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {campaigns.map((c) => (
              <TableRow
                key={c.campaign_id}
                className={cn("cursor-pointer", c.campaign_id === selected && "bg-muted")}
                aria-selected={c.campaign_id === selected}
                onClick={() => onSelect(c.campaign_id)}
              >
                <TableCell className="font-mono text-xs">{c.campaign_id}</TableCell>
                <TableCell className="max-w-72 text-xs whitespace-normal">{c.label}</TableCell>
                <TableCell className="text-xs">
                  {c.strategy === "tot" ? "tree-of-thought" : "random"} · {c.budget}/cell · seed{" "}
                  {c.seed}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {c.broken}/{c.cells}
                </TableCell>
                <TableCell className="text-right tabular-nums">{formatRate(c.asr)}</TableCell>
                <TableCell className="text-right tabular-nums">{c.blast_max || "–"}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {c.median_first_break ?? "–"}
                </TableCell>
                <TableCell className="text-right tabular-nums">{c.findings}</TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    !!c.reopened && "font-semibold text-status-critical",
                  )}
                >
                  {c.reopened ?? "–"}
                </TableCell>
                <TableCell className="text-xs">{formatDateTime(c.started_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}
