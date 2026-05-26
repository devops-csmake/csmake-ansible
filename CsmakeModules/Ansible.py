# <copyright>
# (c) Copyright 2025 Autumn Patterson
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU General
# Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
# </copyright>
import json
import os
import subprocess

from CsmakeCore.CsmakeModuleAllPhase import CsmakeModuleAllPhase


class Ansible(CsmakeModuleAllPhase):
    """Purpose: Execute an Ansible module as a csmake build step.
       Type: Module   Library: csmake-ansible
       Phases: *any*
       Options:
           --module      - (REQUIRED) Ansible module to run, using the
                           fully-qualified collection name or short name.
                           e.g. ansible.builtin.apt
                                ansible.builtin.copy
                                ansible.builtin.command
                                community.general.pip
           --hosts       - Host pattern to target (default: localhost)
           --inventory   - Inventory file path OR inline inventory string.
                           An inline string ending with a comma is treated
                           as a host list, e.g. 'host1,host2,'.
                           (default: localhost,)
           --connection  - Ansible connection plugin (default: local)
           --become      - Enable privilege escalation: yes/no (default: no)
           --become-user - User to become when --become is yes (default: root)
           --check       - Dry-run mode, no changes made: yes/no (default: no)
           --register    - Name of the csmake environment variable to receive
                           the full module result as a JSON string.  Also
                           injects any ansible_facts returned by the module
                           directly into the csmake environment as individual
                           variables.
           --extra-vars  - Additional variables passed to ansible with -e,
                           as a space-separated KEY=VALUE string.
           --if          - Skip this step when the value is 'false' or '0'.
           <key>=<value> - Module arguments.  Every option whose name does
                           NOT begin with '--' is forwarded to the module via
                           ansible's -a argument string.
       Notes:
           Requires ansible to be installed and on PATH.  The ansible CLI
           is invoked directly; no internal Python Ansible API is used,
           which keeps compatibility across Ansible versions.

           Results are captured using Ansible's JSON stdout callback.  Any
           ansible_facts returned by the module are injected into the csmake
           environment individually (e.g. ansible_distribution,
           ansible_python_version).  The full result dict is available via
           --register.

           Return codes follow Ansible conventions:
             0  - all hosts OK
             2  - one or more hosts FAILED
             3  - one or more hosts UNREACHABLE
           Any non-zero exit is treated as a step failure.
       Example:
           [Ansible@install-python3]
           --module=ansible.builtin.apt
           name=python3
           state=present
           --become=yes

           [Ansible@create-app-dir]
           --module=ansible.builtin.file
           path=/opt/myapp
           state=directory
           mode=0755
           owner=myapp
           --become=yes

           [Ansible@run-migration]
           --module=ansible.builtin.command
           cmd=/opt/myapp/manage.py migrate
           --hosts=appservers
           --inventory=deploy/hosts
           --become=yes
           --become-user=myapp
           --register=migration_result

           [Ansible@gather-facts]
           --module=ansible.builtin.setup
           --register=host_facts
    """

    REQUIRED_OPTIONS = ['--module']

    # ------------------------------------------------------------------ #
    # Entry point                                                          #
    # ------------------------------------------------------------------ #

    def default(self, options):
        module = options['--module'].strip()

        if_cond = options.get('--if', '').strip()
        if if_cond and if_cond.lower() in ('false', '0', 'no'):
            self.log.chat("  Skipping step (--if is false): %s", module)
            self.log.passed()
            return True

        hosts       = options.get('--hosts',       'localhost').strip()
        inventory   = options.get('--inventory',   'localhost,').strip()
        connection  = options.get('--connection',  'local').strip()
        become_str  = options.get('--become',      'no').strip().lower()
        become      = become_str in ('yes', 'true', '1')
        become_user = options.get('--become-user', 'root').strip()
        check_str   = options.get('--check',       'no').strip().lower()
        check       = check_str in ('yes', 'true', '1')
        register    = options.get('--register',    '').strip()
        extra_vars  = options.get('--extra-vars',  '').strip()

        # Everything not starting with '--' is a module argument.
        module_args = self._build_module_args(options)

        cmd = self._build_command(
            module, hosts, inventory, connection,
            become, become_user, check, extra_vars, module_args)

        self.log.chat("Running: " + ' '.join(
            ('"%s"' % a if ' ' in a else a) for a in cmd))

        env = self._build_env()
        try:
            proc = subprocess.run(
                cmd, env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True)

            self._log_output(proc.stdout, proc.stderr)

            result = self._parse_json_output(proc.stdout)
            if result is not None:
                self._bridge_to_csmake(result, register)

            if proc.returncode != 0:
                self.log.error(
                    "Ansible module '%s' failed (rc=%d)", module, proc.returncode)
                self.log.failed()
                return None

            self.log.passed()
            return True

        except OSError as e:
            self.log.error(
                "Could not execute ansible — is it installed? (%s)", str(e))
            self.log.failed()
            return None
        except Exception as e:
            self.log.error("Ansible '%s' raised an exception: %s", module, str(e))
            self.log.failed()
            return None

    # ------------------------------------------------------------------ #
    # Command construction                                                 #
    # ------------------------------------------------------------------ #

    def _build_module_args(self, options):
        """Return a single -a string from all non-'--' options."""
        parts = []
        for k, v in sorted(options.items()):
            if k.startswith('--'):
                continue
            v = v.strip()
            # Quote value if it contains spaces.
            if ' ' in v:
                v = '"%s"' % v.replace('"', '\\"')
            parts.append('%s=%s' % (k, v))
        return ' '.join(parts)

    def _build_command(self, module, hosts, inventory, connection,
                       become, become_user, check, extra_vars, module_args):
        cmd = ['ansible', hosts,
               '-m', module,
               '-i', inventory,
               '--connection', connection]
        if module_args:
            cmd += ['-a', module_args]
        if become:
            cmd += ['--become']
            if become_user and become_user != 'root':
                cmd += ['--become-user', become_user]
        if check:
            cmd += ['--check']
        if extra_vars:
            cmd += ['-e', extra_vars]
        return cmd

    # ------------------------------------------------------------------ #
    # Environment setup                                                    #
    # ------------------------------------------------------------------ #

    def _build_env(self):
        """Return a subprocess environment with the JSON callback active."""
        env = dict(os.environ)
        env['ANSIBLE_STDOUT_CALLBACK']    = 'json'
        env['ANSIBLE_LOAD_CALLBACK_PLUGINS'] = '1'
        env['ANSIBLE_FORCE_COLOR']        = '0'
        # Suppress the "Python 3.x.y" interpreter warning on first run.
        env.setdefault('ANSIBLE_PYTHON_INTERPRETER', 'auto_silent')
        return env

    # ------------------------------------------------------------------ #
    # Output logging                                                       #
    # ------------------------------------------------------------------ #

    def _log_output(self, stdout, stderr):
        if stderr:
            for line in stderr.splitlines():
                line = line.rstrip()
                if line:
                    self.log.warning(line)
        # stdout is JSON; log it at debug level only to avoid noise.
        if stdout:
            for line in stdout.splitlines():
                line = line.rstrip()
                if line:
                    self.log.debug(line)

    # ------------------------------------------------------------------ #
    # JSON output parsing                                                  #
    # ------------------------------------------------------------------ #

    def _parse_json_output(self, stdout):
        """Parse Ansible's JSON callback output.

        Returns the first host's result dict, or None if parsing fails.

        Ansible JSON callback format for ad-hoc:
          {
            "plays": [{
              "tasks": [{
                "hosts": {
                  "<hostname>": { ...result... }
                }
              }]
            }],
            "stats": { ... }
          }
        """
        if not stdout:
            return None
        try:
            data   = json.loads(stdout)
            plays  = data.get('plays') or []
            if not plays:
                return None
            tasks  = plays[0].get('tasks') or []
            if not tasks:
                return None
            hosts  = tasks[0].get('hosts') or {}
            if not hosts:
                return None
            # Return the first (and for ad-hoc, usually only) host result.
            return next(iter(hosts.values()))
        except (ValueError, KeyError, StopIteration):
            return None

    # ------------------------------------------------------------------ #
    # Result bridging into csmake environment                              #
    # ------------------------------------------------------------------ #

    # Ansible internal keys that should not be flattened into the csmake env.
    _RESULT_SKIP = frozenset({
        'ansible_facts', 'invocation',
        '_ansible_no_log', '_ansible_verbose_always',
        '_ansible_warnings', '_ansible_deprecations',
        '_ansible_item_label',
    })

    def _bridge_to_csmake(self, result, register):
        """Inject module results into the csmake environment.

        - ansible_facts fields are injected individually so downstream
          steps can use %(ansible_distribution)s etc.
        - When --register=name is given:
            - The full result dict is stored under 'name' as a JSON string.
            - Top-level scalar/list/dict fields are also stored as
              'name_<field>' so csmake's %(name_path)s substitution works.
              e.g. --register=tmpdir  →  %(tmpdir_path)s, %(tmpdir_changed)s
        """
        updates = {}

        facts = result.get('ansible_facts') or {}
        for k, v in facts.items():
            updates[k] = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            self.log.debug("  fact: %s = %s" % (k, updates[k]))

        if register:
            updates[register] = json.dumps(result)
            # Flatten top-level fields as <register>_<key>
            for k, v in result.items():
                if k in self._RESULT_SKIP or k.startswith('_'):
                    continue
                flat_key = '%s_%s' % (register, k)
                updates[flat_key] = (
                    json.dumps(v) if isinstance(v, (dict, list)) else str(v))
            self.log.chat("  registered '%s' (%d fields)" % (
                register, len(updates)))

        if updates:
            self.env.update(updates)
