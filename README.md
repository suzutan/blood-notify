# blood-notify

Send a text message to Discord webhooks, ntfy, Gotify or generic webhooks
with the `notify` Blood package or CLI. **v0.1 is unreleased.** The examples
use stubs. Delivery to live services has not been verified.

> Blood's TLS and cryptography are unaudited. Do not use them in production.

## Build and test

Use [Blood v0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
and Clang 16 or later. The workspace pins the compiler and `package.lock` pins
the HTTP dependencies.

```sh
blood pkg fetch
git diff --exit-code -- package.lock
blood check --frozen
blood test --frozen
blood build notify_cli.main --dev --frozen -o ./notify
```

With `TMPDIR` set to a writable scratch directory, run
`python3 tests/cli.py ./notify` for loopback tests and `python3 tests/examples.py`
to run the examples in a separate local workspace.

## CLI

Set `NOTIFY_URLS` to one service URL per line, then run `notify "message"`.
The CLI checks every line before sending. It exits with **0** for success,
**1** if any delivery failed (including an empty message), or **2** for
invalid arguments or configuration.

By default the CLI rejects plaintext HTTP and private addresses. Two independent
environment variables accept comma-separated, zero-based line numbers in
`NOTIFY_URLS`. For example, `NOTIFY_ALLOW_HTTP=1` allows the second destination
to request plaintext with `?transport=http`. `NOTIFY_ALLOW_PRIVATE_IPS=1`
allows it to reach a private address. Plaintext on a LAN requires both.
Update permissions when reordering lines.

## Library

Before adding `notify`, declare Blood's [`http` package](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/http/README.md)
as a direct dependency and grant its dependencies the capabilities they need.
For a standalone app, start with this `package.blood`. In a workspace, put
`toolchain` and `grants` in `workspace.blood` and keep `deps` in the app's manifest.

```text
Package {
    name: "app"
    toolchain: "0.0.25"
    deps: [
        Dep { name: "http", source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
    ]
    grants: [
        Grant { via: ["http", "schedule"], caps: [.Clock] }
        Grant { via: ["http", "tls"], caps: [.Fs] }
        Grant { via: ["http", "tls.io"], caps: [.Fs, .Net] }
    ]
}
```

Use a local workspace dependency before release. Once the v0.1.0 tag exists,
run this command in the app directory.

```sh
blood pkg add github:suzutan/blood-notify@v0.1.0 --name notify --caps Clock,Fs,Net,Process,Random,Scheduler
```

Use the same two calls for one or many destinations. A configuration error
prevents the entire send.

```text
notify.configure(urls: [str]) -> notify.Sender fails { notify.ConfigError }
notify.send(sender: notify.Sender, body: str) -> Vec<notify.Outcome>
    needs { http.Client, std.sys.Clock }
```

- `configure` performs no I/O. It returns an opaque, reusable `Sender` that owns
  its settings. Both calls borrow their arguments.
- `ConfigError` is `EmptyList`, `BadUrl { index: u64 }`, `UnsupportedService { index: u64 }`
  or `BadOption { index: u64 }`. Report the first invalid entry, counting from zero.
- `send` returns one `Outcome` per input, in order, including duplicates.
  `Accepted` means the client successfully read a 2xx response for every part.
  `Failed { accepted_parts: u64, cause: DeliveryError }` counts only confirmed parts.
  Both `Outcome` and `DeliveryError` are `Copy`.
- `DeliveryError` is `EmptyBody` (no requests), `Blocked` (network policy),
  `Transport` (including DNS, TLS and timeouts) or `Http { status: u16 }`.
  Identify failures by vector index. Results, errors and CLI diagnostics omit
  URLs, credentials, headers, bodies and raw client errors.

## Examples

These snippets share one namespace. The final test calls the first helper.

### Send once

The caller supplies the URL from configuration. A program can provide
`http.Client.Host` in `main` for live HTTP and a clock.

```blood
fn announce(url: str) -> notify.Outcome
    needs { http.Client, std.sys.Clock } fails { notify.ConfigError } {
    let sender = notify.configure([url.clone()])?
    let results = notify.send(sender, "Build passed")
    results[0]
}
```

### Check a partial failure

The first destination returns 503. The second accepts the message.

```blood
test "one failure does not stop delivery" {
    provide { http.Client.Stub(.empty()), std.sys.Clock.Test } {
        http.ClientStubCtrl.on_post("/primary", 503, "")
        http.ClientStubCtrl.on_post("/backup", 200, "")
        let sender = notify.configure([
            "ntfy://example.invalid/primary",
            "ntfy://example.invalid/backup",
        ])?
        let results = notify.send(sender, "Build passed")
        assert results.len() == 2
        assert results[0] is .Failed { accepted_parts: 0, cause: .Http { status: 503 } }
        assert results[1] is .Accepted
    }
}
```

### Inspect the body offline

`needs` names the services a function uses. `provide` selects their implementations.
This test calls the same `announce` helper without a network connection.

```blood
test "announce posts the build result" {
    provide { http.Client.Stub(.empty()), std.sys.Clock.Test } {
        http.ClientStubCtrl.on_post("/builds", 200, "")
        let result = announce("ntfy://example.invalid/builds")?
        assert result is .Accepted
        let requests = http.ClientStubCtrl.requests()
        assert requests.len() == 1
        assert requests[0].body == http.ClientBody.Text { data: "Build passed" }
    }
}
```

## Service URLs

Angle brackets mark placeholders and square brackets mark optional parts.
The links point to Shoutrrr's parsers. Unlisted options fail configuration.

| Service | URL form | Scope compared with Shoutrrr |
| --- | --- | --- |
| [Discord webhook][discord] | `discord://<credential>@<id>` | Same order, numeric ID, no thread or raw mode. POST JSON `content`. |
| [ntfy][ntfy] | `ntfy://<host>[:<port>]/<topic>` | Require a host and one topic. No base path or authentication. POST plain text. |
| [Gotify][gotify] | `gotify://<host>[:<port>][/<base>]/<app-key>` | Keep the final path segment as the application key. Send it only in `X-Gotify-Key` with JSON to `/message` under the base path. |
| [Generic webhook][generic] | `generic://<host>[:<port>]/<path>` | Plain-text POST only. No templates, custom headers or query forwarding. |

Only ntfy and Gotify accept `?priority=<n>` for integers 1–5. Pass the number
through as the ntfy `Priority` header or Gotify JSON `priority`. Omit it by default.

## Delivery and transport

- Split Discord text at 2,000 UTF-16 units and ntfy text at 4,096 UTF-8 bytes,
  preserving Unicode scalar boundaries. Send other bodies whole. Stop at the
  first failed part for that destination and continue with the next destination.
  Resending the whole message can duplicate accepted parts.
  Before [ntfy v2.39.0](https://github.com/binwiederhier/ntfy/releases/tag/v2.39.0),
  servers could treat a part exactly at the default 4,096-byte limit as an attachment.
- Retry only HTTP 429, at most twice per part. Wait the integer number of
  seconds in `Retry-After` (0–60). A missing or invalid delay, a longer wait
  or a third 429 ends the part with `Http { status: 429 }`.
- Use HTTPS and reject LAN/private addresses by default. For non-Discord
  destinations, `transport=http` explicitly requests plaintext. The live client
  must also set `allow_http: true`. Private addresses independently require
  `allow_private_ips: true`. Combine query options with `&`. Scope exceptions
  to a separate [ClientFetch](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/http/client/live.blood)
  provider for the intended destination. The CLI does this for each line.
  Library callers supply the client and must preserve these policies.
  Use a single-hop client without redirect or retry middleware.

## Blood v0.0.25 constraints

Blood provides [service injection](https://github.com/anomalyco/blood/blob/v0.0.25/docs/guide/effects.md),
[URL parsing](https://github.com/anomalyco/blood/blob/v0.0.25/std/url.blood)
and the [HTTP stub](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/http/client/stub.blood).
The CLI's `http.ClientFetch` connects over [IPv4 only](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/http/h1/fetch.blood#L1069-L1088)
and buffers each response. Even after a 2xx status, delivery can return
`Transport` if the client cannot finish reading the body, for example when it
exceeds the [default 8 MiB limit](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/http/client/request.blood#L6-L7).

Blood's live clients load system trust roots and expose no per-client custom
CA bundle ([#2936](https://github.com/anomalyco/blood/issues/2936)).
[Blood may break compatibility before 1.0](https://github.com/anomalyco/blood/blob/v0.0.25/README.md).

[discord]: https://github.com/nicholas-fedor/shoutrrr/blob/4fba5b0b48cc9a99997e77ee2fc3b95020946f57/pkg/services/chat/discord/discord_config.go
[ntfy]: https://github.com/nicholas-fedor/shoutrrr/blob/4fba5b0b48cc9a99997e77ee2fc3b95020946f57/pkg/services/push/ntfy/ntfy_config.go
[gotify]: https://github.com/nicholas-fedor/shoutrrr/blob/4fba5b0b48cc9a99997e77ee2fc3b95020946f57/pkg/services/push/gotify/gotify_config.go
[generic]: https://github.com/nicholas-fedor/shoutrrr/blob/4fba5b0b48cc9a99997e77ee2fc3b95020946f57/pkg/services/specialized/generic/generic_config.go
