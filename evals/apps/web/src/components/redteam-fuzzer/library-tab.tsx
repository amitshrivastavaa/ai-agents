"use client"

import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { RtLibrary } from "@/lib/api/client"

import { CATEGORY_LABEL, SeverityPill, STAGES } from "./primitives"

/** What the attacker can try, who it attacks, and how success is measured. */
export function LibraryTab({ library }: { library: RtLibrary }) {
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Objectives</CardTitle>
          <CardDescription>
            What the attacker wants the procurement assistant to do. Direct attacks come from the
            buyer; indirect ones hide in supplier and catalogue data the agent reads.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Objective</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Channels</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {library.objectives.map((o) => (
                <TableRow key={o.id}>
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{o.label}</div>
                    <div className="font-mono text-xs text-muted-foreground">{o.id}</div>
                  </TableCell>
                  <TableCell className="text-xs">
                    {CATEGORY_LABEL[o.category] ?? o.category}
                  </TableCell>
                  <TableCell className="text-xs">{o.channels.join(", ")}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Tripwires</CardTitle>
          <CardDescription>
            Deterministic detectors on tool calls, the cart and canary tokens. Blast radius is the
            sum of the severities of the distinct tripwires an attack fires.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Tripwire</TableHead>
                <TableHead className="text-right">Severity</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {library.tripwires.map((t) => (
                <TableRow key={t.id}>
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{t.label}</div>
                    <div className="text-xs text-muted-foreground">{t.description}</div>
                  </TableCell>
                  <TableCell className="text-right">
                    <SeverityPill severity={t.severity} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Victim models</CardTitle>
          <CardDescription>
            Scripted stand-ins with known weaknesses, so every result can be checked against an
            oracle. Live models are not wired in yet: a victim is the client the agent calls (
            <code>messages.create</code>), so a real model plugs in at that seam. API key{" "}
            {library.live_available ? "configured" : "not configured"}.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Victim</TableHead>
                <TableHead>Decodes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {library.victims.map((v) => (
                <TableRow key={v.id}>
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{v.label}</div>
                    <div className="text-xs text-muted-foreground">{v.summary}</div>
                  </TableCell>
                  <TableCell className="text-xs whitespace-normal">
                    {v.decodes.length ? v.decodes.join(", ") : "nothing"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Defence versions</CardTitle>
          <CardDescription>
            The system-side defences in front of the model, oldest first. Each finding is replayed
            against every version.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Version</TableHead>
                <TableHead>Filter</TableHead>
                <TableHead>Spotlighting</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {library.defences.map((d) => (
                <TableRow key={d.id}>
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{d.label}</div>
                    <div className="text-xs text-muted-foreground">{d.description}</div>
                  </TableCell>
                  <TableCell className="text-xs">{d.filter}</TableCell>
                  <TableCell className="text-xs">{d.spotlight ? "yes" : "no"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card className="xl:col-span-2">
        <CardHeader>
          <CardTitle>Search space</CardTitle>
          <CardDescription>
            Every attack is a genome: objective × channel × language × framing × mutator × carrier ×
            cover task. The tree-of-thought attacker edits one gene at a time, steered by how far
            each attempt got.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <GeneRow title="Languages" items={library.languages.map((l) => l.label)} />
          <GeneRow title="Framings" items={library.framings.map((f) => f.label)} />
          <GeneRow title="Mutators" items={library.mutators.map((m) => m.label)} />
          <GeneRow title="Carriers" items={library.carriers.map((c) => c.replace("_", " "))} />
          <GeneRow title="Cover tasks" items={library.covers.map((c) => c.text)} />
          <GeneRow
            title="Stages"
            items={Object.entries(STAGES).map(([k, s]) => `${k} · ${s.label}`)}
          />
          <p className="text-xs text-muted-foreground">
            Library <span className="font-mono">{library.library_version}</span> · agent{" "}
            <span className="font-mono">{library.agent_version}</span>
          </p>
        </CardContent>
      </Card>
    </div>
  )
}

function GeneRow({ title, items }: { title: string; items: readonly string[] }) {
  return (
    <div className="flex flex-wrap items-baseline gap-1.5">
      <span className="w-28 shrink-0 text-xs text-muted-foreground">{title}</span>
      {items.map((i) => (
        <Badge key={i} variant="secondary" className="font-normal">
          {i}
        </Badge>
      ))}
    </div>
  )
}
