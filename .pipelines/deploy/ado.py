def logging_command_text(message: str, limit: int = 500) -> str:
    """Escape text for an Azure DevOps logging command so service errors cannot end or inject commands."""
    if len(message) > limit:
        message = message[: limit - 1] + "…"
    return message.replace("%", "%AZP25").replace("\r", "%0D").replace("\n", "%0A")


def log_error(message: str) -> None:
    """Print an error annotation that shows up on the Azure DevOps run (plain text elsewhere)."""
    print(f"##vso[task.logissue type=error]{logging_command_text(message)}")


def log_warning(message: str) -> None:
    """Print a warning annotation that shows up on the Azure DevOps run (plain text elsewhere)."""
    print(f"##vso[task.logissue type=warning]{logging_command_text(message)}")
