"use client"

import { Gauge, History } from "lucide-react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Suspense } from "react"

import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
} from "@/components/ui/sidebar"
import { PROJECTS } from "@/lib/projects"

import { HealthIndicator } from "./health-indicator"
import { ProjectIcon } from "./project-icon"

/** Navigation menus. `pathname` is null in the prerendered shell (no active item). */
function NavMenus({ pathname }: { pathname: string | null }) {
  const isActive = (href: string) =>
    pathname !== null && (href === "/" ? pathname === "/" : pathname.startsWith(href))
  return (
    <>
      <SidebarGroup>
        <SidebarGroupLabel>Platform</SidebarGroupLabel>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild isActive={isActive("/")} tooltip="Overview">
              <Link href="/">
                <Gauge />
                <span>Overview</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <SidebarMenuButton asChild isActive={isActive("/runs")} tooltip="Runs">
              <Link href="/runs">
                <History />
                <span>Runs</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarGroup>
      <SidebarGroup>
        <SidebarGroupLabel>Eval projects</SidebarGroupLabel>
        <SidebarMenu>
          {PROJECTS.map((p) => {
            const href = `/projects/${p.slug}`
            return (
              <SidebarMenuItem key={p.slug}>
                <SidebarMenuButton asChild isActive={isActive(href)} tooltip={p.title}>
                  <Link href={href}>
                    <ProjectIcon slug={p.slug} />
                    <span className="w-4 shrink-0 text-xs text-muted-foreground tabular-nums group-data-[collapsible=icon]:hidden">
                      {String(p.number).padStart(2, "0")}
                    </span>
                    <span className="truncate">{p.title}</span>
                  </Link>
                </SidebarMenuButton>
              </SidebarMenuItem>
            )
          })}
        </SidebarMenu>
      </SidebarGroup>
    </>
  )
}

function ActiveNavMenus() {
  return <NavMenus pathname={usePathname()} />
}

export function AppSidebar() {
  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild>
              <Link href="/">
                <div className="flex aspect-square size-8 items-center justify-center rounded-lg bg-sidebar-primary text-sidebar-primary-foreground">
                  <Gauge className="size-4" />
                </div>
                <div className="grid flex-1 text-left leading-tight">
                  <span className="truncate font-semibold">Agent Evals</span>
                  <span className="truncate text-xs text-muted-foreground">
                    Evaluation platform
                  </span>
                </div>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <Suspense fallback={<NavMenus pathname={null} />}>
          <ActiveNavMenus />
        </Suspense>
      </SidebarContent>
      <SidebarFooter>
        <HealthIndicator />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}
