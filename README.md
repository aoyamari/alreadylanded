# alreadylanded

**The gateway said 502. The issue was already there.**

A small personal agent on a [Fly.io Sprite](https://fly.io/sprites/) that files your promises as GitHub issues, and a local proxy that checks whether an issue is already there before it sends one again. Built for Fly.io Hack-mas 2026.

[![alreadylanded demo](https://img.youtube.com/vi/nQyQ2nW-E0o/hqdefault.jpg)](https://youtu.be/nQyQ2nW-E0o)

**Watch the demo (1:50): [on YouTube](https://youtu.be/nQyQ2nW-E0o) or [on X](https://x.com/callmeaoyama/status/2139055043215237121)**

When a Sprite falls asleep while a connector request is open, the service still finishes the work, but the agent wakes up to `502 bridge_error: Socket not connected`. An agent that retries then does the same thing twice. We measured how often, and fixed it.

## The numbers

Same agent code in both columns. Only the address it talks to changes. Counts come from what the service really stored, not from what the agent believed.

<!-- table:start -->
| | Asked for | Without the proxy | With the proxy |
|---|---:|---|---|
| Real GitHub, Sprite suspended during the request | 20 | 39 stored (19 twice) | **20 stored** |
| Slow service, Sprite falls asleep by itself | 20 | 40 stored (20 twice) | **20 stored** |
| Slow service, Sprite suspended by force | 20 | 40 stored (20 twice) | **20 stored** |
| Real GitHub, Sprite restored after the send | 5 | 10 stored (5 twice) | **5 stored** |
| Slow service, Sprite restored during or after the send | 10 | 20 stored (10 twice) | **10 stored** |
| 40 sends at once, three rounds | 120 | 48 stored (72 never) | **120 stored** |
<!-- table:end -->

Without the proxy, the agent got a 502 on its first try in 59 sleep trials. The service stored all 59 of those requests, 49 of them before the agent even saw the 502.

## What happens

1. The agent sends a request through a Sprites connector. Nobody else is connected to the Sprite.
2. The service is quiet while it works. A silent open request does not count as activity, so after the idle timeout the Sprite is suspended.
3. The service finishes. Its answer has nowhere to go.
4. The Sprite wakes, and the gateway tells the agent 502.
5. The agent does what many API SDKs do with a 502: it tries again.

A restore has the same effect from the other side: the disk goes back, including the note that said "sent", but the message does not come back.

## The agent

Tell it what you promised, in plain words:

> Pay the rent by Friday; send Rina the slides tomorrow

It reads promises with simple rules: it splits the text and looks for a date. There is no AI model in this path. The code has an option to use one, but that option has not been tested.

It answers at once, then files one GitHub issue per promise in the background, with no connection open. That is exactly when a Sprite goes to sleep. Tell it the same promise again, or restore the Sprite to last week, and there is still one issue, as long as your text gives the same task and date and the issue still has its hidden marker. See [Limits](#limits).

It reaches GitHub through a Sprites connector. No token is on the Sprite.

![The agent's page: four promises, one marked "Already there, not sent again", and the log of every connector call, including one 502 after an 11.2 second sleep](docs/page.png)

Screenshot from commit `a720189`. The process column now shows only the program name, not its arguments.

## What the proxy does

The agent calls `http://127.0.0.1:8502/v1/gateway/...` instead of `http://sprite.internal/v1/gateway/...`. The rest of the path is the same.

| | |
|---|---|
| **Stays awake** | Takes a short `sprite-env keep-awake` lease before a request leaves, renews it while requests are open, and gives it back. A longer lease held by someone else is left alone. |
| **Sends once** | Gives each action a key made from the action itself, so the key survives a restore. The key travels inside the action, as a hidden marker in the issue body. Action and receipt land together or not at all. |
| **Checks before it repeats** | Looks for the receipt before every send and after every unclear answer, and waits until the service has had time to finish. Within one attempt, only a full search that starts after that time may lead to a second send. If it cannot read the record, it does not send. A marker alone is not proof: there must be exactly one issue with it, and its title and text must be the ones we send. If an issue has the marker but is not the only one, or says something else, the answer is "unknown", and nothing is sent. |
| **Tells two 502s apart** | "Stream limit exceeded" never left the Sprite, so it is safe to send again. "Socket not connected" may have landed, so it is checked first. |
| **Keeps to 16 at once** | The 17th open request is refused by the gateway. The docs say 32. |
| **Writes it down** | Process ID, program name, endpoint, status, duration and time asleep for every connector call, in `fly sprites logs`. Never command lines, headers or query strings. We found no per-call history anywhere else: not in the dashboard, the CLI, the API or the Sprite's own logs. |

The record lives at the service, reached through the same connector. There is no database, and a restore of the Sprite's disk does not erase it.

## Why not just keep a ledger?

A ledger or a diary tells the agent what it meant to do. That is useful, and other agents do it well. It does not settle the case measured here: the agent wrote down "sending", got a 502, and the service had already finished. The ledger then says "unknown", and somebody has to look.

This proxy does the looking. It asks the service itself whether this exact action is there, and only then decides to send again or to stop. No approval step, and no model in the decision.

## Quickstart

You need a Sprites 2 organization, `flyctl` v0.5.34 or later on your PATH, and a GitHub repository for the issues. Python standard library only: nothing to install on the Sprite.

```bash
git clone https://github.com/aoyamari/alreadylanded && cd alreadylanded
python3 -m unittest discover -s tests          # optional: local, no Sprite, about a minute and a half
fly auth login
fly sprites create my-agent --skip-console
```

1. In the Fly.io dashboard, add a Custom API connector for `https://api.github.com`. Use a fine-grained token for that one repository with "Issues: read and write" and nothing else. Allow only your Sprite, and only `/repos/OWNER/REPO/*`.
2. Open one issue in the repository to hold the send notes, and remember its number.
3. Install the proxy and the agent:

```bash
./install.sh my-agent OWNER/REPO CONNECTOR_ID LEDGER_ISSUE_NUMBER
```

4. Open the address it prints and type `Pay the rent by Friday`. The page says "Working", then "Filed", and the repository has one new issue.

The address is private by default: only signed-in admins of your organization can open it. Keep it that way, because the page has no login of its own. `fly sprites logs my-agent` shows the calls. To clean up, run `fly sprites destroy my-agent`, then delete the connector and the token.

## Check the saved evidence

This needs no Sprite and no account. It recounts run `r2`, the one in the table, from the saved files:

```bash
python3 lab/score.py r2                  # prints the counts and rewrites lab/results/results.json
git diff --exit-code lab/results         # prints nothing: the recount is identical
```

It shows that the table follows from the saved files. It cannot show what GitHub stored that day.

All 276 trials of `r2` and the runs before it, including failed ones, are in [`lab/results/trials.jsonl`](lab/results/trials.jsonl). Four early pilot trials that timed out are next to it, and so are the stored messages and issues.

## Run a new experiment

This creates real issues, uses Sprite credit and takes about an hour. The steps describe how `r2` was set up. They have not been repeated from a clean clone.

1. Create two Sprites for the agent, one per arm, and one for the slow service. Run `lab/slow_service.py` there as the `http` service, with a public address.
2. Add two Custom API connectors: GitHub as in the quickstart, and the address of the slow service.
3. Copy `lab/lab.example.json` to `lab/lab.json` and fill in your Sprites and connector IDs.
4. On the Sprite in `github_sprite`, write `{"github_issue": {"settle_s": 15, "ledger_issue": N}}` to `~/alreadylanded.json`.
5. Use a new run name and an empty results folder. Names that were used before would mix with the saved data.

```bash
mv lab/results lab/results-r2 && mkdir lab/results
./lab/install.sh SPRITE                  # once for each of the two agent Sprites
./lab/all.sh r3
curl -s https://SLOW_SERVICE/messages > lab/results/service.json
gh api --paginate "repos/OWNER/REPO/issues?state=all&per_page=100" --jq '.[] | {created_at, marker: ((.body // "") | contains("<!-- alreadylanded:")), number, title}' | jq -s . > lab/results/github_issues.json
python3 lab/score.py r3
```

What each scenario does:

- **Falls asleep by itself:** the service takes 20 seconds, the Sprite's idle timeout is 10 seconds. Keep-awake is what helps here.
- **Suspended by force:** `suspend` is called during a 12-second request. This also ends the keep-awake lease, so the receipt check has to do the work. Half the trials wake the Sprite while the service is still busy.
- **Real GitHub:** GitHub stores an issue in about 0.4 seconds, so the suspend is timed to fall inside the request.
- **Restore:** a checkpoint is taken before the send and restored after it. In half of the slow-service trials, the restore happens while the request is still running.
- **40 at once:** three rounds of 40 parallel sends.

The agent retries twice, one second apart, on any 5xx or broken connection.

## Limits

- One of the 20 GitHub trials without the proxy slept too late and stored a single issue. It is counted as it happened.
- The suspends in the GitHub trials are timed on purpose. The numbers say what happens when a Sprite sleeps inside a request, not how often your Sprite will.
- "Sends once" covers creating GitHub issues and a simple message API. Each other service needs a small adapter that can find its own receipt. Any other write is passed on and logged, and tried again only if it never left the Sprite. Run `r2` had no such writes, so that part is not measured.
- In run `r2`, each of the 195 actions sent through the proxy was stored once. That is a result, not an exactly-once guarantee.
- After an unclear answer, the proxy looks for the issue until 15 seconds after the request went out, and then once more. If GitHub shows it later than that, the proxy can send it a second time. This did not happen in the measured runs.
- That wait can be shorter than 15 seconds after a restore, and also when the proxy cannot read GitHub's answer after a 502 and the agent tries again. In both cases, only the send notes tell the proxy that a request may still be running. It reads at most 100 notes from the last 20 seconds or so, and a note is written before the request waits for a free place. A second send is still possible then.
- It is safe with only one proxy per destination. The lock against sending the same action twice lives inside one proxy. Two proxies that send to the same repository can both send it.
- Apart from the cases in this list, a restore is covered against double sends when the same action is sent again. It is not a backup: a promise you told the agent after the checkpoint, and that was not sent before the restore, can be lost.
- Capitals, extra spaces, and a question mark, exclamation mark or quote at either end do not make a new promise. Other punctuation does: C++ and C# are two promises. This holds for the task after the agent has taken it out of your text. Before that, extra spaces or capitals can still change the date, the ID or the number of promises: `next  week` or `Remind  me` with two spaces, or `, AND` in capitals, are not recognized.
- IDs from older versions are not migrated. A promise with punctuation inside it, such as "Call Jean-Luc", gets a new ID and is filed again if you tell it again. Start an old installation with a clean outbox, and do not repeat promises that are already filed.
- A broken line in the agent's outbox is moved to `outbox.bad.jsonl` and logged with its line number. It is not repaired: that promise has to be told again.
- If someone edits a filed issue or copies its text with the marker, a later resend that reaches the proxy ends as "Not confirmed" and needs a person to look. This works only while the marker is still in the issue. If an edit removes it and the agent's local state is lost, the proxy can create a second issue. This check is for GitHub issues. The simple message API is matched by its reference only.
- If a promise cannot be filed after three tries, the page says "Not confirmed". It is tried again when the agent restarts or when you tell it again, not on a timer.
- A process can skip the proxy and call the gateway directly. Connector access is granted to the whole Sprite.
- Checking costs four extra GitHub calls for each issue in our test repository, between one and two seconds. It was three until that repository passed 100 issues: the receipt search reads 100 issues per call.
- The receipt search reads the newest 1,000 entries, issues and pull requests together. In a repository with 1,000 or more, it cannot be sure, so it sends nothing and confirms nothing.
- The table was measured with a small test client that shares the agent's sending code. The agent itself was checked by hand on a Sprite: a normal send, a suspend during a send, and a restore, with one issue each time.
- GitHub was tested through a Custom API connector with a fine-grained token, not through the OAuth connector.
- Measured on 1 January 2027 on Sprites 2, in `iad`, on the Free plan.
- The numbers here and in the video come from commit `a720189`. Later commits changed what is logged, how a receipt is searched and matched, when the proxy may send again, how promises get their ID, and how the agent and the proxy handle cut-off answers, broken outbox lines and bad input. Those changes have local tests. The experiment was not run again.

## License

MIT
