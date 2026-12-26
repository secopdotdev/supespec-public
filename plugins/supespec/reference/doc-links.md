# Document links: `orchkit links`

Links to project documents, in a table a reader can click. Nothing here opens new access or skips a sign-in.

docport, named below, is a separate document server that is not part of this repository. Without its settings there is
no Web or LAN link, and everything else works.

## Verbs
| Command | Does |
|---|---|
| `orchkit links table [FILE...]` | Prints one row per file: document, what it is for, status, last change, links (all four). No file: `progress.md` and `roadmap.md`. Links the file where it is, so an unmerged worktree copy opens. |
| `orchkit links stamp FILE...` | Writes or refreshes the file's own row between `[//]: # (orchkit:begin links)` and `[//]: # (orchkit:end links)`, after the title. The row holds no link unless `stamp_links` is on (see Settings); then VS Code, Web and LAN, never Open: docport refuses a whole page that holds a `file:` link. Links name the main checkout. `CLAUDE.md` and `AGENTS.md` get one line, no table. |
| `orchkit links stamp --all` | The tracked plans, designs, specs, constitution, open handoffs, acceptance documents and `CLAUDE.md`/`AGENTS.md`. Never `progress.md` or `roadmap.md`. |
| `orchkit links stamp --templates` | Adds an empty block to Spec Kit's spec, plan and constitution templates; the tasks template stays as upstream ships it. Run it again after a vendor update. A project that pins a template byte for byte will fail its pin. |
| `orchkit links check FILE...` | On the LAN (else this machine) fetches docport's raw form and compares the bytes, and fetches the page the links name (`/-/d/`), which must answer `200`. Asks the DNS name without credentials and wants a sign-in challenge; `200` there is a failure. Only GET, no redirect followed. |

Exit 0 ok; 1 a file refused or a check reported (other bytes, no docport link, no sign-in challenge); 2 broken
settings, an exposed link, a page that does not open or no answer; 64 usage. `orchkit new` fills the block of the plan,
design, handoff or acceptance document it creates, with the same links as `stamp`.

## Which files
A file is linked only when its real path (symlinks and `..` resolved) is a regular file in the main checkout or in a
worktree that `git worktree list` names. A worktree outside the main checkout has no docport address: its files get no
Web or LAN link, `table` shows their path in that worktree, and `check` reports that there is nothing to fetch. `stamp`
writes main-checkout links into them, as into any worktree's copy.

## Columns
- **For**: frontmatter `description`, else the `**Goal:**` line, else the first prose line (100 characters).
- **Status**: frontmatter `status`, else `N/M tasks ticked`, else `-`.
- **Last change**: the local date of the last commit that changed the file outside its links block. `table` says
  `uncommitted` for a changed or untracked file; `stamp` writes today's date for one.

For a file that is not Markdown, only the name, date and local links are shown.

## Link forms
| Link | Form |
|---|---|
| Open | `<file_prefix><absolute path>`: Windows' default app for the file. `table` only |
| VS Code | `vscode://vscode-remote/wsl+<distro><absolute path>:1:1`; with `vscode_form = "unc"` `vscode://file//wsl.localhost/<distro><absolute path>:1:1`; outside WSL `vscode://file<absolute path>:1:1` |
| Web | `https://<docport_dns>/p/<id>/-/d/<path in project>` |
| LAN | `http://<lan_ip>:<lan_port>/p/<id>/-/d/<path in project>` |

`<id>` is the label of the docport root holding the project, then the main checkout's path below that root. A project
under no root has no Web or LAN link. Every path segment is percent-encoded. The final `:1:1` (line and column) makes
VS Code open a file: without it, it offers to open a folder.

## Settings
Three files, each winning over the one before, key by key:

1. `~/.config/supespec/links.toml`
2. `.supespec/links.toml` in the main checkout
3. `.supespec/links.toml` in the current worktree (the one the command runs in; for `orchkit new`, the one it writes to)

All optional; an unknown key or wrong type stops the command. An empty string turns that link off.

| Key | Default |
|---|---|
| `docport_dns` | `[internet] hostname` in `~/.config/docport/config.toml`, only when `enabled` |
| `lan_port` | docport's `[lan] port` |
| `lan_ip` | the `src` address of `ip -4 route get 192.0.2.1` (asks the routing table, sends nothing); none without `ip` or a route. None when docport binds `127.0.0.1` |
| `file_prefix` | `file://wsl.localhost/<distro>` in WSL (`WSL_DISTRO_NAME`, else `wslpath -w /`), else `file://` |
| `editor` | `vscode`, or `none` |
| `vscode_form` | `remote` (open in the WSL window), or `unc` (open the Windows share path) |
| `stamp_links` | `false`. `true` puts links into stamped blocks. Only `~/.config/supespec/links.toml` can turn it on; a project file can turn it off |

```toml
docport_dns = "docs.example.com"
lan_ip = "192.0.2.10"
lan_port = 8080
```

In WSL with NAT networking the detected address is the virtual one, which other devices cannot reach: set `lan_ip` to
the Windows host's LAN address.

## Committed blocks and public repositories
A stamped block is committed with the file, so by default it holds no link: the row has the title, purpose, status and
date only. `orchkit new` does the same. Stamping a file again with the setting off removes links that are there.

To get links in stamped blocks, put this in your own `~/.config/supespec/links.toml`:

```toml
stamp_links = true
```

The blocks then hold your home folder path (in the VS Code link) and, with docport set up, your host name and LAN
address. In a repository others will read, add `stamp_links = false` to its `.supespec/links.toml`.

`orchkit links table` is not affected: it prints to the terminal and always shows the links.
