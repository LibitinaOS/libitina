Velocity reads systemwide flag definitions from `/etc/VelocityFlags.json` and applies overrides from `/home/VelocityConf.json`. 

If you are using LibitinaOS images built by BuildTool, Velocity is already set up for you. You can use `velocity` to configure flags. 

On an existing Linux installation, you need to configure Velocity manually. To do this, run `sudo python3 Velocity/init.py` from the repository to install the definitions and use `python3 Velocity/velocity.py` in place of `velocity`.

# Commands

- `velocity list` shows definitions, available choices, and effective values.
- `velocity list --json` prints the same information as JSON for scripts.
- `velocity get FLAG` prints the effective choice for a flag.
- `sudo velocity set FLAG CHOICE` saves a systemwide override.
- `sudo velocity set FLAG default` restores the flag's defined default.
- `sudo velocity reset` restores every flag to its defined default.

Python components running from the repository can use
`Velocity.velocity.get_choice(flag_id)`.
