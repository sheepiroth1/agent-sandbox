```
+----------------------------------------------------------------------------------------------------------------------+
| Agent Sandbox                                                                                                        |
+----------------------------------------------------------------------------------------------------------------------+
+---------------------------- [Sandbox]-+  
| * <harness>                           |
| ------------------------------------- |  Network Log (7)     Network Rules (2)     Filesystem Rules (2)
| /path/to/cached/project         <-run |  ---------------
|                                       |  7 total   * 3 allowed   * 4 blocked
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
                                           

^c quit  up/dn/lt/rt/Tab navigate  / search  o status  n network  f filesystem                                 v0.34.0
```
> [!CHANGE]
> - `Network Rules` tab shows per-project and baseline. Indicate it as a column
> - for `Filesystem Rules`, maybe change it to the docker mounts? Like which files or folders are mounted or symlinked
> - the network log, rules, etc are only for that selected sandbox on the left
> - the "new sandbox" allows user to select the harness and project folder. for the harness, we'll populate it from the available containerfile. 
> - clicking on the sandbox will enter the container like how we run the agent_sandbox_start.py --harness xx 
