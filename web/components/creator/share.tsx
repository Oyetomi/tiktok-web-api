"use client";

import { CheckIcon, CopyIcon, DownloadSimpleIcon } from "@phosphor-icons/react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { Report } from "@/lib/api";
import { drawReport } from "@/lib/picture";

export function ShareDialog({ report, open, onOpenChange }: { report: Report; open: boolean; onOpenChange: (open: boolean) => void }) {
  const [picture, setPicture] = useState<{ blob: Blob; url: string } | null>(null);
  const [said, setSaid] = useState<"" | "copied" | "failed">("");

  useEffect(() => {
    if (!open) return;
    let url = "";
    let gone = false;
    setPicture(null);
    setSaid("");
    drawReport(report).then(
      (blob) => {
        if (gone) return;
        url = URL.createObjectURL(blob);
        setPicture({ blob, url });
      },
      () => !gone && setSaid("failed"),
    );
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [open, report]);

  const copy = async () => {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": picture!.blob })]);
      setSaid("copied");
    } catch {
      setSaid("failed");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Save picture</DialogTitle>
          <DialogDescription>@{report.creator.username} in one picture, ready to post or send.</DialogDescription>
        </DialogHeader>
        <div className="aspect-video overflow-hidden rounded-lg border bg-accent">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          {picture ? <img src={picture.url} alt={`Report for @${report.creator.username}`} className="size-full" /> : <div className={said ? "" : "size-full animate-pulse bg-muted"} />}
        </div>
        <div className="flex items-center justify-end gap-2">
          <span role="status" className="mr-auto text-xs text-muted-foreground">
            {said === "failed" && (picture ? "Your browser didn't allow copying. Save it instead." : "The picture couldn't be made. Try again.")}
          </span>
          <Button variant="outline" onClick={copy} disabled={!picture}>
            {said === "copied" ? <CheckIcon className="text-ok" /> : <CopyIcon />} {said === "copied" ? "Copied" : "Copy"}
          </Button>
          <Button disabled={!picture} render={<a href={picture?.url} download={`${report.creator.username}-tiktok.png`} />} nativeButton={false}>
            <DownloadSimpleIcon /> Save
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
