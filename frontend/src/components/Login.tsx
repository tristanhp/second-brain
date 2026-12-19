import { useState } from "react";

import { api, messageOf } from "../lib/api";
import { Button } from "./paper/button";
import { Card, CardHeader, CardTitle } from "./paper/card";
import { Input, Label } from "./paper/input";

export function Login({ message, onLogin }: { message: string; onLogin: () => void }) {
  const [password, setPassword] = useState("");
  const [problem, setProblem] = useState(message);

  return (
    <main className="mx-auto max-w-sm px-4 pt-16">
      <Card ruled>
        <CardHeader>
          <CardTitle>Second Brain</CardTitle>
        </CardHeader>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            setProblem("");
            try {
              await api("/auth/login", { method: "POST", json: { password } });
              onLogin();
            } catch (error) {
              setProblem(messageOf(error));
            }
          }}
          className="flex flex-col items-start gap-4 px-6 py-5"
        >
          <div className="w-full">
            <Label htmlFor="password">Password</Label>
            <Input id="password" type="password" autoComplete="current-password" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />
          </div>
          <Button type="submit">Log in</Button>
          <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
        </form>
      </Card>
    </main>
  );
}
