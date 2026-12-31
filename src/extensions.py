"""Only administrator-selected installed entry points run. Never load from a delegated project."""
from functools import lru_cache
import os,pluggy

spec=pluggy.HookspecMarker("dsh_team")
hook=pluggy.HookimplMarker("dsh_team")


class Hooks:
    @spec
    def instruction(self,role):
        """Return extra role-specific instructions."""

    @spec
    def check(self,role,files):
        """Return a rejection string or None for a candidate manifest."""

    @spec(firstresult=True)
    def adapter(self,role,attempt):
        """Return argv for an installed DSH-compatible JSONL adapter, or None."""


@lru_cache(maxsize=1)
def registry():
    manager=pluggy.PluginManager("dsh_team")
    manager.add_hookspecs(Hooks)
    for name in os.environ.get("DSH_TEAM_PLUGINS","").split(","):
        if name.strip() and not manager.load_setuptools_entrypoints("dsh_team",name.strip()):
            raise RuntimeError("Missing configured plugin: "+name)
    manager.check_pending()
    return manager


def command(job, default):
    argv=registry().hook.adapter(role=job.get("role","execute"),attempt=job.get("attempts",1))
    if argv is None:
        return default()
    if (not isinstance(argv,list) or not argv or not all(isinstance(arg,str) for arg in argv)
            or not os.path.isabs(argv[0]) or not os.path.isfile(argv[0]) or argv[-1]!="-"):
        raise ValueError("Expected installed adapter with absolute executable and stdin")
    return list(argv)


def validate(job,manifest):
    failures=registry().hook.check(role=job.get("role","execute"),files=dict(manifest))
    if failures:
        raise ValueError("Extension rejected output: "+str(failures[0])[:280])


def team_plugins():
    """List loaded trusted extensions and provided hook names."""
    manager=registry()
    return {name:[caller.name for caller in manager.get_hookcallers(plugin)]
            for name,plugin in manager.list_name_plugin()}
