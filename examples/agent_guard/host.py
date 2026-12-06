"""Narrow Linux/POSIX host for structured file replacement, with no shell tool.

The host owns the workspace namespace and policy engine. Untrusted callers may
propose paths/content; they cannot rename directories, change policy, or execute
processes. This is not an OS sandbox for separately running untrusted code.
"""
import os
import stat


from predicate.runtime.capabilities import HostCapabilities, workspace_resource as resource_path


class GuardedWriter:
    """Authorize and write through pinned descriptors without following symlinks."""

    def __init__(self, workspace, engine, *, capabilities):
        if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
            raise RuntimeError("GuardedWriter requires POSIX dir_fd and O_NOFOLLOW")
        self.engine = engine
        identities = engine.facts("Self")
        if len(identities) != 1:
            raise ValueError("a host-controlled Self identity is required")
        self.agent = identities[0].agent
        if not isinstance(capabilities, HostCapabilities) or capabilities.actor != self.agent:
            raise ValueError("capabilities must belong to the host-controlled Self identity")
        self.capabilities = capabilities
        self.root = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def close(self):
        if self.root is not None:
            os.close(self.root)
            self.root = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def execute(self, request):
        """The request interface accepts data only; unknown fields/operations fail closed."""
        if not isinstance(request, dict) or set(request) != {"operation", "path", "content"}:
            raise ValueError("write requests require only operation, path, and content")
        if request["operation"] != "write":
            raise PermissionError("unsupported host operation")
        return self.write(request["path"], request["content"])

    def write(self, path, content):
        if self.root is None:
            raise RuntimeError("writer is closed")
        name = self.capabilities.authorize("write", path)
        if not isinstance(content, str):
            raise TypeError("content must be text")
        encoded = content.encode("utf-8")
        result = self.engine.hook("pre-tool-use", [("ToolCallProposed", {
            "agent": self.agent, "tool": "write", "args": {"path": name}})])
        if result.verdict != "allow":
            raise PermissionError(f"file operation requires approval: {result.verdict}")
        # Never re-open a checked pathname through an absolute string. Each
        # component is opened relative to its already pinned parent descriptor.
        parent = os.dup(self.root)
        try:
            parts = name.split("/")
            for part in parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=parent)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise PermissionError("only regular, unshared files may be replaced")
                # Validate before truncating; symlinks, hard links and devices
                # cannot redirect this write into another resource.
                os.ftruncate(fd, 0)
                data = memoryview(encoded)
                while data:
                    count = os.write(fd, data)
                    if count <= 0:
                        raise OSError("short write")
                    data = data[count:]
            finally:
                os.close(fd)
        finally:
            os.close(parent)
