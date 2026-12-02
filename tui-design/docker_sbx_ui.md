# Network Rules Tab
```
+-----------------------------------------------------------------------------------------------------------------------------------------------+
| Sandbox    Image    Network Rules (Global)                                                                                        (Ctrl+s) *  |
+-----------------------------------------------------------------------------------------------------------------------------------------------+
+---------------------------------------------+  /path/to/project_X
| run_indicator_symbol <harness>  <stale?>    |
| ------------------------------------------- |  Network Log (0)     Network Rules (8)     Filesystem Rules (2)
| /path/to/project_1                    <-run |  -----------------------------------------------------------------------------------------------
|                                             |  
|                                             |    Proto Hosts                                                                  Values     Type
| ------------------------------------------- |  -----------------------------------------------------------------------------------------------
| stop/start exec       remove       info     |  * TCP   **.amazonaws.com:443, **.googleapis.com:443, azure.com:443...  delete      36    Allow
+---------------------------------------------+  * TCP   **.lencr.org:80, **.lencr.org:443, ocsp.digicert.com:80, crl...            30    Allow
                                                 * TCP   172.20.192.1:8080                                                           1    Allow
+---------------------------------------------+  * TCP   api.anthropic.com:443, statsig.anthropic.com:443, platform.cla...          23    Allow
| run_indicator_symbol <harness>  <stale?>    |  * TCP   archive.ubuntu.com:443, archive.ubuntu.com:80, security.ubuntu...          16    Allow
| ------------------------------------------- |  * TCP   github.com:443, **.github.com:443, **.githubusercontent.com:443...         33    Allow
| /path/to/project_2                    <-run |  * TCP   localhost:8080                                                              1    Allow
|                                             |  * TCP   registry.npmjs.org:443, npmjs.com:443, npmjs.org:443, npm.duck...          56    Allow
|                                             |
| ------------------------------------------- |
| stop/start exec       remove       info     |
+---------------------------------------------+

+---------------------------------------------+
| run_indicator_symbol <harness>  <stale?>    |
| ------------------------------------------- |
| /path/to/project_3                    <-run |
|                                             |
|                                             |
| ------------------------------------------- |
| stop/start exec       remove       info     |
+---------------------------------------------+

+---------------------------------------------+
|                                             | 
|               + New Sandbox                 |  
|                                             |  -----------------------------------------------------------------------------------------------
+---------------------------------------------+  0 allowed entries  .  0 blocked entries

^c quit  up/dn/lt/rt/Tab navigate  / search  o type  a add rule  r remove resource  n network  f filesystem                              v0.50.1
```
> [!COMMENT]
> - `Network Rules` tab shows per-project and baseline. Indicate it as a column. No need show proto. Show one line per entry instead of the one above. Show both IP and Domain. Separate the port out to its own column as we have single port, range port, multiple port. Column is sortable
> - the "new sandbox" allows user to select the harness and project folder. for the harness, we'll populate it from the available containerfile. 
> - clicking on the sandbox will enter the container like how we run the agent-sandbox-start.py --harness xx 
> - in-focus elements are bolded. Do not use the arrow
> - the `<-run` is to indicate press `enter` to run the sandbox. the `<-` is a enter unicode symbol
> - the top layer `Sandbox` and `Image` and `Network Rules (baseline)` is added by me. Thought i'll be good to use that space for different overall functions.
> - the `Network Rules (baseline)` need to create UI for it

# Network Log tab
```
+----------------------------------------------------------------------------------------------------------------------+
| Docker Sandboxes  Run coding agents in isolated environments safely                                      (Ctrl+s) *  |
+----------------------------------------------------------------------------------------------------------------------+
                                         [Sandbox]
+---------------------------------------+  claude-SBX
| * claude-SBX                       vS |
| ------------------------------------- |  Network Log (7)     Network Rules (2)     Filesystem Rules (2)
| Claude Code                     <-run |  ---------------
| /Users/hr/Desktop/SBX                 |
| 0%/10c . 11.8GB . 1GB . 1m            |  7 total   * 3 allowed   * 4 blocked
| ------------------------------------- |
| stop      exec      remove      info  |  Date ^            Host                                        Hits   Status
+---------------------------------------+  -----------------------------------------------------------------------------
                                           * 01 Jul, 12:47:17  api.anthropic.com                             21  Allowed
+---------------------------------------+  * 01 Jul, 12:47:13  platform.claude.com                 allow      6  Blocked
|                                       |  * 01 Jul, 12:47:08  claude.com                                     3  Allowed
|                                       |  * 01 Jul, 12:46:46  download.docker.com                            2  Blocked
|             + New Sandbox             |  * 01 Jul, 12:46:46  ports.ubuntu.com                               8  Blocked
|                                       |  * 01 Jul, 12:46:38  downloads.claude.ai                           10  Allowed
|                                       |  * 01 Jul, 12:46:37  raw.githubusercontent.com                      2  Blocked
+---------------------------------------+
                                           -----------------------------------------------------------------------------
                                           3 allowed entries   4 blocked entries

^c quit  up/dn/lt/rt/Tab navigate  / search  o status  n network  f filesystem                                 v0.34.0
```
> [!COMMENT]
> - ignore everything on the left. only focus on the right portion where it shows the network log
> - `Network Log` tab shows per-project and baseline. Indicate it as a column. No need show proto. Show one line per entry instead of the one above. Show both IP and Domain. Separate the port out to its own column. Column is sortable


# New Sandbox
```
+-----------------------------------------------------------------------------------------------------------------------------------+
| Docker Sandboxes  Run coding agents in isolated environments safely                                                   (Ctrl+s) *  |
+-----------------------------------------------------------------------------------------------------------------------------------+
                                    [Sandbox]
+---------------------------------------------+
| # shell-keepass-3                           |
| ------------------------------------------- |
| Shell sandbox                               |
| /home/user/my_project/keepass               |
| stopped                                     |
| ------------------------------------------- |
| start           exec                        |
+---------------------------------------------+  +-------------------------------------------------------------------------------+
                                                 | Create Sandbox                                                       2/3   x |
+---------------------------------------------+  | Choose the agent runtime for the sandbox.                                       |
| # shell-keepass-2                           |  | ----------------------------------------------------------------------------- |
| ------------------------------------------- |  | Available agents                                                              |
| Shell sandbox                               |  |                                                                               |
| /home/user/my_project/keepass               |  | +-------------------------------------------------------------------------+ | |
| stopped                                     |  | | Claude Code                                                  [Anthropic] | |
| ------------------------------------------- |  | | claude                                                                  | | |
| start           exec                        |  | +-------------------------------------------------------------------------+ | |
+---------------------------------------------+  | +-------------------------------------------------------------------------+ | |
                                                 | | Codex                                                          [OpenAI] | |
+---------------------------------------------+  | | codex                                                                   | | |
| # shell-keepass-1                           |  | +-------------------------------------------------------------------------+ | |
| ------------------------------------------- |  | +-------------------------------------------------------------------------+ | |
| Shell sandbox                               |  | | Cursor                                                         [Cursor] | |
| /home/user/my_project/keepass               |  | | cursor                                                                  | | |
| stopped                                     |  | +-------------------------------------------------------------------------+ | |
| ------------------------------------------- |  | +-------------------------------------------------------------------------+ | |
| start           exec                        |  | | Devin                                                       [Cognition] | |
+---------------------------------------------+  | | devin                                                                   | | |
                                                 | +-------------------------------------------------------------------------+ | |
+---------------------------------------------+  | +-------------------------------------------------------------------------+ | |
|                                             |  | | Docker Agent                                                   [Docker] | |
|               + New Sandbox                 |  | | docker-agent                                                            | | |
|                                             |  | +-------------------------------------------------------------------------+ | |
+---------------------------------------------+  | +-------------------------------------------------------------------------+ | |
                                                 | | Gemini CLI                                                     [Google] | |
                                                 | | gemini                                                                  | | |
                                                 | +-------------------------------------------------------------------------+ | |
                                                 | +-------------------------------------------------------------------------+ | |
                                                 | | OpenCode                                                     [OpenCode] | |
                                                 | | opencode                                                                | | |
                                                 | +-------------------------------------------------------------------------+ | |
                                                 | +-------------------------------------------------------------------------+ | |
                                                 | | Shell sandbox                                                           | | |
                                                 | | shell                                                                   | | |
                                                 |                                                                        [Next <-] |
                                                 +-------------------------------------------------------------------------------+

^c quit  up/dn/lt/rt/Tab navigate  Enter/c create  n network                                                                v0.50.1
```
> [!COMMENT]
> - The create sandbox is a new page. The docker sbx shows all these pre-built packs. for us, we'll just let the user specify the project folder (ideal if can suggest based on OS path), the harness (based on the containerfile), use or skip egress gateway (default is use), ipv6 (default is no), and other settings in the agent-sandbox-start. Enforce the agent-sandbox path also. Not allowed to create there
