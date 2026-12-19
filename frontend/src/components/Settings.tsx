// What can reach the notes besides this page: API tokens and connected apps.

import { useCallback, useEffect, useState } from "react";

import { api, messageOf, type Grant, type Token } from "../lib/api";
import { day } from "../lib/format";
import { Button } from "./paper/button";
import { Checkbox } from "./paper/checkbox";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "./paper/dialog";
import { Input, Label } from "./paper/input";
import { StickyNote } from "./paper/sticky-note";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./paper/tabs";

const used = (at: string | null) => (at ? `last used ${day(at)}` : "never used");

export function Settings({ onLogout }: { onLogout: () => void }) {
  const [problem, setProblem] = useState("");
  const logout = async (path: string) => {
    try {
      await api(path, { method: "POST" });
      onLogout();
    } catch (error) {
      setProblem(messageOf(error));
    }
  };

  return (
    <div className="column">
      <Tabs defaultValue="apps">
        <TabsList>
          <TabsTrigger value="apps">Apps</TabsTrigger>
          <TabsTrigger value="tokens">Tokens</TabsTrigger>
          <TabsTrigger value="device">Device</TabsTrigger>
        </TabsList>
        <TabsContent value="apps">
          <h2 className="text-xl font-semibold">Connected apps</h2>
          <p className="text-(--ink-muted)">Apps you approved, such as a Claude connector. Each name is the app's own claim.</p>
          <Grants />
        </TabsContent>
        <TabsContent value="tokens">
          <h2 className="text-xl font-semibold">API tokens</h2>
          <Tokens />
        </TabsContent>
        <TabsContent value="device">
          <h2 className="mb-4 text-xl font-semibold">This device</h2>
          <div className="flex flex-wrap gap-4">
            <Button variant="paper" onClick={() => void logout("/auth/logout")}>Log out</Button>
            <Button variant="ghost" onClick={() => void logout("/auth/logout-everywhere")}>Log out everywhere</Button>
          </div>
          <p role="alert" className="typed mt-3 text-sm text-(--danger)">{problem}</p>
        </TabsContent>
      </Tabs>
    </div>
  );
}

function useCredentials<T extends { revoked_at: string | null }>(path: string) {
  const [items, setItems] = useState<T[] | null>(null);
  const [problem, setProblem] = useState("");
  const refresh = useCallback(async () => {
    try {
      setItems((await api<T[]>(path)).filter((item) => !item.revoked_at));
    } catch (error) {
      setProblem(messageOf(error));
    }
  }, [path]);
  useEffect(() => void refresh(), [refresh]);
  return { items, problem, setProblem, refresh };
}

function Row({ name, detail, onRevoke }: { name: string; detail: string; onRevoke: () => Promise<void> }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-dashed border-(--edge) py-3">
      <div>
        <p>{name}</p>
        <p className="caps">{detail}</p>
      </div>
      <Dialog>
        <DialogTrigger asChild>
          <Button size="sm" variant="ghost" className="!text-(--danger)">Revoke</Button>
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Revoke {name}?</DialogTitle>
            <DialogDescription>It stops working at once.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="paper">Keep it</Button>
            </DialogClose>
            <DialogClose asChild>
              <Button variant="danger" onClick={() => void onRevoke()}>Revoke it</Button>
            </DialogClose>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Grants() {
  const { items, problem, setProblem, refresh } = useCredentials<Grant>("/oauth/grants");
  return (
    <>
      <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
      {items?.map((grant) => (
        <Row
          key={grant.id}
          name={grant.client_name}
          detail={`${grant.scopes.join(", ")} · approved ${day(grant.created_at)} · ${used(grant.last_used_at)}`}
          onRevoke={() => api(`/oauth/grants/${grant.id}`, { method: "DELETE" }).then(refresh, (e) => setProblem(messageOf(e)))}
        />
      ))}
      {items?.length === 0 && <p className="caps mt-3">No connected apps.</p>}
    </>
  );
}

function Tokens() {
  const { items, problem, setProblem, refresh } = useCredentials<Token>("/tokens");
  const [name, setName] = useState("");
  const [write, setWrite] = useState(false);
  const [days, setDays] = useState("");
  const [secret, setSecret] = useState("");
  const [copied, setCopied] = useState(false);

  return (
    <>
      {items?.map((token) => (
        <Row
          key={token.id}
          name={token.name}
          detail={`${token.prefix}… · ${token.scopes.join(", ")} · ${used(token.last_used_at)}${token.expires_at ? ` · expires ${day(token.expires_at)}` : ""}`}
          onRevoke={() => api(`/tokens/${token.id}`, { method: "DELETE" }).then(refresh, (e) => setProblem(messageOf(e)))}
        />
      ))}
      {items?.length === 0 && <p className="caps mt-3">No tokens.</p>}
      <form
        className="mt-6 flex flex-col items-start gap-4"
        onSubmit={async (event) => {
          event.preventDefault();
          setProblem("");
          try {
            const scopes = write ? ["notes:read", "notes:write"] : ["notes:read"];
            const json = { name, scopes, expires_in_days: days ? Number(days) : null };
            setSecret((await api<{ token: string }>("/tokens", { method: "POST", json })).token);
            setCopied(false);
            setName("");
            setWrite(false);
            setDays("");
            await refresh();
          } catch (error) {
            setProblem(messageOf(error));
          }
        }}
      >
        <div className="w-full">
          <Label htmlFor="token-name">Name of the new token</Label>
          <Input id="token-name" required maxLength={64} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <label className="flex items-center gap-3">
          <Checkbox checked={write} onCheckedChange={(on) => setWrite(on === true)} />
          Allow it to add and change notes
        </label>
        <div className="w-full">
          <Label htmlFor="token-days">Days until it expires (empty: never)</Label>
          <Input id="token-days" type="number" min={1} max={3650} inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} />
        </div>
        <Button type="submit" variant="paper">Create token</Button>
        <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
      </form>
      {secret && (
        <div role="status" className="mt-6">
          <StickyNote size={280} attach="tape" rotate={-1} className="[&>div]:!aspect-auto [&>div]:!text-[20px]">
            Copy it now: it is not shown again.
            <code className="secret typed mt-3 block break-all text-[13px]">{secret}</code>
          </StickyNote>
          <Button className="mt-3 block" variant="paper" onClick={() => void navigator.clipboard.writeText(secret).then(() => setCopied(true))}>
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
      )}
    </>
  );
}
