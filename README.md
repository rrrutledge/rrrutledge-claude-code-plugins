# rrrutledge-claude-code-plugins

A curated collection of [Claude Code](https://claude.ai/code) plugins by Russell Rutledge.

## Install

```
/plugin marketplace add rrrutledge/rrrutledge-claude-code-plugins
```

Then install individual plugins:

```
/plugin install <plugin-name>@rrrutledge-plugins
```

## Plugins

### Running Claude Code

| Plugin | What it does |
| ------ | ------------ |
| [safe-compounds](plugins/safe-compounds/) | Approves the commands it can prove are safe, so long sessions run with few permission prompts. |
| [session-mgr](plugins/session-mgr/) | Hands work off between sessions, closes them, and resumes the ones that ended abruptly. |
| [drainer](plugins/drainer/) | Works through email, Teams, Slack, and Trello queues, drafting replies for your review. |

### Browser and code

| Plugin | What it does |
| ------ | ------------ |
| [browser-chauffeur](plugins/browser-chauffeur/) | Browser automation with self-healing recovery: you describe the task, and Claude does it on the website. |
| [git-workflow](plugins/git-workflow/) | Branch, pull request, and code review rules. |
| [ship-plugin](plugins/ship-plugin/) | Merges a pull request and syncs the local checkout. |
| [screenshot](plugins/screenshot/) | Loads your latest Windows screenshot when you mention it. |

### Writing and messages

| Plugin | What it does |
| ------ | ------------ |
| [document-authoring](plugins/document-authoring/) | Drafting, review, and send rules for documents and messages. |
| [message-draft](plugins/message-draft/) | Stages Teams, Slack, and work Outlook drafts for you to send. |
| [mail-filters](plugins/mail-filters/) | Server-side mail filters for mail you never need to see. |

### Mail, chat, and work apps

| Plugin | What it does |
| ------ | ------------ |
| [gmail](plugins/gmail/) | Reads, clears, and drafts Gmail and Google Workspace mail. |
| [ms-graph](plugins/ms-graph/) | Mail and calendar for a personal Microsoft account. |
| [ms-rest](plugins/ms-rest/) | Mail and calendar for a work Microsoft account. |
| [slack](plugins/slack/) | Reads, marks read, and drafts in Slack. |
| [teams](plugins/teams/) | Reads and sends Microsoft Teams messages. |
| [trello](plugins/trello/) | Trello cards, comments, labels, checklists, and blocked-card dependencies. |
| [trello-outreach](plugins/trello-outreach/) | An outreach funnel kept on Trello boards. |

### Google, design, and publishing

| Plugin | What it does |
| ------ | ------------ |
| [google-calendar](plugins/google-calendar/) | Calendar events and meetings. |
| [google-docs](plugins/google-docs/) | Reads and edits Google Docs. |
| [google-drive](plugins/google-drive/) | Drive files and Slides decks. |
| [google-photos](plugins/google-photos/) | Downloads picked Google Photos. |
| [google-sheets](plugins/google-sheets/) | Reads and writes Google Sheet rows. |
| [google-forms](plugins/google-forms/) | Creates Google Forms. |
| [canva](plugins/canva/) | Canva uploads, folders, and design editing. |
| [marketing-confluence-page](plugins/marketing-confluence-page/) | Marketing-style Confluence pages. |
| [revealjs](plugins/revealjs/) | reveal.js presentations. |

## Contributing

Bug reports, ideas, and pull requests are welcome.
Start with [CONTRIBUTING.md](CONTRIBUTING.md).
[GOVERNANCE.md](GOVERNANCE.md) says who decides and how to become a maintainer.

## License

[MIT](LICENSE)
