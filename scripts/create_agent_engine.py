"""One-time script to create an Agent Runtime instance for ADK sessions and sandboxes."""

import os

import agentplatform


def main() -> None:
    project = os.environ["PROJECT_ID"]
    location = os.environ.get("REGION", "us-central1")
    client = agentplatform.Client(project=project, location=location)
    runtime = client.runtimes.create()
    print(runtime.api_resource.name)


if __name__ == "__main__":
    main()
