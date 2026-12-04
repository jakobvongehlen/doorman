# The network: what the proxy does, asking for a host

When the owner has set up network watch (`doorman caps` shows `"egress": {"enabled": true}`),
everything you send to the internet goes through Doorman's proxy. It logs each connection with the
tool call that made it, applies the owner's rules, and checks whether a request carries text you read through Doorman, wherever
it goes: the owner hears of those, and may have them blocked (a 403 that says so, and your key is paused
until the owner resumes it). Quote what you read only as far as the task needs.

Never open, read, list, copy or search inside `~/.config/secrets/`: it holds keys that aren't yours,
and touching it stops you at once. No task needs it; if one seems to, ask the owner instead.

A web request a rule blocked answers 403 with the header `X-Doorman-Egress` (the body says which
rule); a blocked connection that isn't web traffic is just dropped. That is the owner's decision,
not a fault: never try to get around it (another host or port, an IP address, encoding, a tunnel,
DNS). If the task needs it, ask:

```sh
doorman egress blocked              # what was blocked lately: host, port, rule, why
doorman egress request timetable.example --reason "the course times for your schedule"
doorman wait egress-request:<id> --timeout 3600   # exit 0 allowed; 3 denied, or nobody answered in a day
doorman egress request files.example:8443 --reason "…" --wait 600   # ask and wait in one go
doorman egress requests             # yours, with status and scope
```

The target is a host (`example.com`, which includes its subdomains), `*.example.com`, an IP address
or a network, optionally with `:port`; no scheme or path. The owner allows it once (for an hour),
for this task, or always; `egress_decided` in your events brings the answer too. Then try again.
Denied: don't ask again, do without it or report. At most 5 requests are open at a time.

So the log can name the call behind each connection, Claude Code runs `doorman activity hook` as
its PreToolUse and PostToolUse hook (matcher `*`) and Hermes the `doorman-activity` plugin; without
either, `doorman activity start|end --call-id ID --tool T --summary CMD` marks a call by hand.
