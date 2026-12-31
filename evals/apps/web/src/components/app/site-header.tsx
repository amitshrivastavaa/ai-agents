"use client"

import Link from "next/link"
import { usePathname } from "next/navigation"
import { Fragment, Suspense } from "react"

import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { getProject } from "@/lib/projects"

import { ThemeToggle } from "./theme-toggle"

function crumbs(pathname: string): { label: string; href: string }[] {
  const parts = pathname.split("/").filter(Boolean)
  const out = [{ label: "Overview", href: "/" }]
  if (parts[0] === "projects" && parts[1]) {
    out.push({ label: getProject(parts[1])?.title ?? parts[1], href: pathname })
  } else if (parts[0] === "runs") {
    out.push({ label: "Runs", href: "/runs" })
    if (parts[1]) out.push({ label: parts[1], href: pathname })
  }
  return out
}

function Crumbs({ items }: { items: { label: string; href: string }[] }) {
  return (
    <Breadcrumb>
      <BreadcrumbList>
        {items.map((c, i) => (
          <Fragment key={c.href}>
            {i > 0 && <BreadcrumbSeparator />}
            <BreadcrumbItem>
              {i === items.length - 1 ? (
                <BreadcrumbPage>{c.label}</BreadcrumbPage>
              ) : (
                <BreadcrumbLink asChild>
                  <Link href={c.href}>{c.label}</Link>
                </BreadcrumbLink>
              )}
            </BreadcrumbItem>
          </Fragment>
        ))}
      </BreadcrumbList>
    </Breadcrumb>
  )
}

function PathCrumbs() {
  return <Crumbs items={crumbs(usePathname())} />
}

export function SiteHeader() {
  return (
    <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-2 border-b bg-background/80 px-4 backdrop-blur">
      <SidebarTrigger className="-ml-1" />
      <Separator
        orientation="vertical"
        className="mr-2 data-vertical:h-4 data-vertical:self-center"
      />
      <Suspense fallback={<Crumbs items={[{ label: "Overview", href: "/" }]} />}>
        <PathCrumbs />
      </Suspense>
      <div className="ml-auto">
        <ThemeToggle />
      </div>
    </header>
  )
}
