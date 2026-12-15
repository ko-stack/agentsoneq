# Instructions for your agents

AgentsOneQ works with no changes to your agents: it reads what Herdr and the agents already write.
What it can see that way has limits. It finds a question only in the last lines of the agent's message,
by a question mark or a phrase such as "if you want", it cannot know how long a job will take, and it sees a waiting agent only as "working".

**If you want better feedback on the board, tell your agents to report it themselves.** Paste the block
below into the file your agents read at the start of a session (`AGENTS.md`, `CLAUDE.md` or your
tool's equivalent), in every project where you want it. Translate it if your instructions are in
another language. If `agentsoneq` is not on the agents' PATH, write the full path of the launcher.

```markdown
## Reporting to the board (agentsoneq)

The user watches all agents on one board. Report your state yourself; `$HERDR_PANE_ID` is your pane.
If it is empty, you are not running in Herdr: skip these commands.

- You need a decision or an answer: first do what does not depend on it, then put the question on
  your card and end your turn.
  `agentsoneq ask "$HERDR_PANE_ID" "Mesh 0.2 mm takes 6 h, 0.4 mm takes 40 min. Which one?"`
  One concrete question with the options. It is withdrawn when the user answers or you work again.
  If one option is safe to go ahead with and cheap to undo, name it and how long you will wait:
  `--default "0.4 mm now, 0.2 mm later if needed" --after 2h`. With no answer by then you are told to
  go ahead with it; say so in your report. No default for anything costly, irreversible or outside
  the project (an order, a message to somebody, a long run).
  This includes a turn you end with a choice or a proposal you want a go-ahead for. If you are simply
  done, do not end with an offer out of politeness.
- You wait for something outside yourself (a job, a file, a process): do not loop. Leave a watch and
  end your turn; you are prompted when it holds.
  `agentsoneq watch "$HERDR_PANE_ID" --pid 4242 --then "The solver exited. Read its log."`
  (also `--file <path>`, `--gone <path>`, `--cmd "<shell test>"`)
- You know how long your work will take: `agentsoneq eta "$HERDR_PANE_ID" 40m`
  (also `2h`, `18:30`). Update it when the estimate changes.
- You are about to change something that is not a file of the project (a server, a database, a running
  service, an account): files are tracked between agents, these are not. Run `agentsoneq claims`
  to see who else is working and on what. If you cannot tell whether another agent touches the same
  thing, read its pane yourself (`herdr pane read <pane id> --lines 60`; the id is in that list)
  before you ask the user. Ask the user when it does overlap or stays unclear.
- When you name a file or a folder for the user, write it as a Markdown link with the absolute path,
  `[README.md](/home/me/project/README.md)`: the user can Ctrl-click it in Herdr to open it
  ([Clickable file links](REFERENCE.md#clickable-file-links)).
```

What each line buys you:

| Without the instruction | With it |
|---|---|
| A question is found only in the last lines of the message; one in the middle of a long answer is missed | The question itself is on the card under NEEDS YOU and in the sidebar |
| A small question holds the agent up until you are back | With a default the agent goes ahead after the time it named, and says so in its report |
| A waiting agent polls in a loop (and pays for every check), or stops and forgets | The agent stops; the heartbeat checks, with no model involved, and prompts it |
| The card says "working" | The card counts down: `~25 min left`, `overdue 4 min` |
| An agent asks you whether another agent is using the same server | It looks at the other agent's task and screen itself, and asks you only when they do overlap |
| A path in an answer is text you copy | A Ctrl-click opens the file or the folder |

An agent can forget the first line. `[ask] enforce = true` in the config holds it to it: a turn that ends
with a question or an offer that is not on the card is sent back once
([When an agent asks in passing](REFERENCE.md#a-question-on-the-card)).

Details: [A question on the card](REFERENCE.md#a-question-on-the-card),
[Waiting without polling](REFERENCE.md#waiting-without-polling), [Estimates](REFERENCE.md#estimates).
