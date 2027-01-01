# alreadylanded

**The gateway said 502. The issue was already there.**

A small personal agent on a [Fly.io Sprite](https://fly.io/sprites/) that files your promises as GitHub issues, and a local proxy that makes sure each one is filed once. Built for Fly.io Hack-mas 2026.

When a Sprite falls asleep while a connector request is open, the service still finishes the work, but the agent wakes up to `502 bridge_error: Socket not connected`. An agent that retries then does the same thing twice. We measured how often, and fixed it.

## The numbers

Same agent code in both columns. Only the address it talks to changes. Counts come from what the service really stored, not from what the agent believed.

<!-- table:start -->
<!-- table:end -->

Without the proxy, the agent got a 502 on its first try in <!-- n:502 --> sleep trials. In every one of them the service had stored that first request.

## What happens

1. The agent sends a request through a Sprites connector. Nobody else is connected to the Sprite.
2. The service is quiet while it works. A silent open request does not count as activity, so after the idle timeout the Sprite is suspended.
3. The service finishes. Its answer has nowhere to go.
4. The Sprite wakes, and the gateway tells the agent 502.
5. The agent does what most HTTP clients and SDKs do with a 502: it tries again.

A restore has the same effect from the other side: the disk goes back, including the note that said "sent", but the message does not come back.

## The agent

Tell it what you promised, in plain words:

> Pay the rent by Friday; send Rina the slides tomorrow

It answers at once, then files one GitHub issue per promise in the background, with no connection open. That is exactly when a Sprite goes to sleep. Tell it the same promise again, or restore the Sprite to last week, and there is still one issue.

It reaches GitHub through a Sprites connector. No token is on the Sprite.

## What the proxy does

The agent calls `http://127.0.0.1:8502/v1/gateway/...` instead of `http://sprite.internal/v1/gateway/...`. The rest of the path is the same.

| | |
|---|---|
| **Stays awake** | Takes a short `sprite-env keep-awake` lease before a request leaves, renews it while requests are open, and gives it back. It never shortens a lease someone else holds. |
| **Sends once** | Gives each action a key made from the action itself, so the key survives a restore. The key travels inside the action, as a hidden marker in the issue body. Action and receipt land together or not at all. |
| **Checks before it repeats** | Looks for the receipt before every send and after every unclear answer, and waits until the service has had time to finish. If it cannot read the record, it does not send. |
| **Tells two 502s apart** | "Stream limit exceeded" never left the Sprite, so it is safe to send again. "Socket not connected" may have landed, so it is checked first. |
| **Keeps to 16 at once** | The 17th open request is refused by the gateway. The docs say 32. |
| **Writes it down** | Process ID, command, endpoint, status and duration for every connector call, in `fly sprites logs`. |

The record lives at the service, reached through the same connector. There is no database, and nothing to lose on the Sprite's disk.

## Run it

You need a Sprites 2 organization, `flyctl` v0.5.34 or later, and a repository for the issues.

1. Create a Sprite: `fly sprites create my-agent --skip-console`
2. Add a connector for `https://api.github.com` in the Fly.io dashboard, with a fine-grained token that can only write issues in that one repository. Allow only your Sprite, and only `/repos/OWNER/REPO/*`.
3. Open one issue in the repository to hold the send notes, and remember its number.
4. Install the agent and the proxy:

```bash
./install.sh my-agent OWNER/REPO CONNECTOR_ID LEDGER_ISSUE_NUMBER
```

5. Open the address that `fly sprites url my-agent` prints, and tell it something.

Python standard library only. Nothing to install on the Sprite.

## Run the experiment

Copy `lab/lab.example.json` to `lab/lab.json`, fill in your Sprites and connector IDs, then:

```bash
./lab/install.sh AGENT_SPRITE          # once for each Sprite
./lab/all.sh r1                        # about an hour, most of it waiting for Sprites to sleep
python3 lab/score.py r1                # prints the table and writes lab/results/results.json
python3 -m unittest discover -s tests  # no Sprite needed
```

Every trial, including failed ones, is in [`lab/results/trials.jsonl`](lab/results/trials.jsonl). The stored messages and issues are next to it.

- **Falls asleep by itself:** the service takes 20 seconds, the Sprite's idle timeout is 10 seconds. Keep-awake is what helps here.
- **Suspended by force:** `suspend` is called during a 12-second request. This also ends the keep-awake lease, so the receipt check has to do the work. Half the trials wake the Sprite while the service is still busy.
- **Real GitHub:** GitHub stores an issue in about 0.4 seconds, so the suspend is timed to fall inside the request.
- **Restore:** a checkpoint is taken before the send and restored after it. In half of the slow-service trials, the restore happens while the request is still running.
- **40 at once:** three rounds of 40 parallel sends.

The agent retries twice, one second apart, on any 5xx or broken connection.

## Limits

- The suspends in the GitHub trials are timed on purpose. The numbers say what happens when a Sprite sleeps inside a request, not how often your Sprite will.
- "Sends once" covers creating GitHub issues and a simple message API. Each other service needs a small adapter that can find its own receipt. Any other write is passed on, logged and never repeated by the proxy.
- A process can skip the proxy and call the gateway directly. Connector access is granted to the whole Sprite.
- Checking costs three extra GitHub calls, about one second for each issue.
- The receipt search reads the newest 1,000 issues. Past that it refuses to send.
- GitHub was tested through a Custom API connector with a fine-grained token, not through the OAuth connector.
- Measured on 1 January 2027 on Sprites 2, in `iad`, on the Free plan.

## License

MIT
