import os
from time import sleep

import click
import ubiops as api

from ubiops.utils import zip_dir, files_present_in_dir

from .helpers.deployment_helpers import (
    define_deployment,
    define_deployment_version,
    handle_health_check_input,
    set_default_scaling_parameters,
    update_deployment_file,
    update_existing_deployment_version,
    DEPLOYMENT_CREATE_FIELDS,
    DEPLOYMENT_UPDATE_FIELDS,
    DEPLOYMENT_DETAILS,
    DEPLOYMENT_DETAILS_OPTIONAL,
    DEPLOYMENT_FIELDS_RENAMED,
    DEPLOYMENT_VERSION_CREATE_FIELDS,
)
from .helpers.helpers import get_label_filter
from .helpers.formatting import (
    print_list,
    print_item,
    format_yaml,
    format_requests_reference,
    format_requests_oneline,
    format_json,
)
from .helpers import options
from .requests import get_request_input_output, list_requests

from ..constants import (
    STATUS_UNAVAILABLE,
    STRUCTURED_TYPE,
    DEFAULT_IGNORE_FILE,
    UPDATE_TIME,
    IMPLICIT_ENVIRONMENT_FILES,
)
from ..exceptions import UbiOpsException
from ..utils import (
    init_client,
    read_json,
    read_yaml,
    write_yaml,
    get_current_project,
    set_dict_default,
    write_blob,
    default_zip_name,
    parse_json,
)


LIST_ITEMS = ["last_updated", "name", "labels"]


@click.group(name=["deployments", "dpl"], short_help="Manage your deployments")
def commands():
    """
    Manage your deployments.
    """

    return


@commands.command(name="list", short_help="List deployments")
@options.LABELS_FILTER
@options.LIST_FORMATS
def deployments_list(labels, format_):
    """
    List all your deployments in your project.

    The `<labels>` option can be used to filter on specific labels.
    """

    label_filter = get_label_filter(labels)

    project_name = get_current_project()
    if project_name:
        client = init_client()
        deployments = client.deployments_list(project_name=project_name, labels=label_filter)
        client.api_client.close()
        print_list(items=deployments, attrs=LIST_ITEMS, sorting_col=1, fmt=format_)


@commands.command(name="get", short_help="Get details of a deployment")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.DEPLOYMENT_YAML_OUTPUT
@options.QUIET
@options.GET_FORMATS
def deployments_get(deployment_name, output_path, quiet, format_):
    """
    Get the deployment settings, like, input_type and output_type.

    If you specify the `<output_path>` option, this location will be used to store the
    deployment settings in a yaml file. You can either specify the `<output_path>` as file or
    directory. If the specified `<output_path>` is a directory, the settings will be
    stored in `deployment.yaml`.
    """

    project_name = get_current_project(error=True)

    client = init_client()
    deployment = client.deployments_get(project_name=project_name, deployment_name=deployment_name)
    client.api_client.close()

    if output_path is not None:
        dictionary = format_yaml(
            item=deployment,
            required_front=DEPLOYMENT_DETAILS,
            optional=DEPLOYMENT_DETAILS_OPTIONAL,
            rename=DEPLOYMENT_FIELDS_RENAMED,
            as_str=False,
        )
        yaml_file = write_yaml(output_path, dictionary, default_file_name="deployment.yaml")
        if not quiet:
            click.echo(f"Deployment file is stored in: {yaml_file}")
    else:
        print_item(
            item=deployment,
            row_attrs=LIST_ITEMS,
            required_front=["id", *DEPLOYMENT_DETAILS],
            optional=DEPLOYMENT_DETAILS_OPTIONAL,
            required_end=["creation_date", "last_updated", "default_version"],
            rename=DEPLOYMENT_FIELDS_RENAMED,
            fmt=format_,
        )


@commands.command(name="create", short_help="Create a deployment")
@options.DEPLOYMENT_NAME_OVERRULE
@options.DEPLOYMENT_YAML_FILE
@options.OVERWRITE
@options.CREATE_FORMATS
def deployments_create(deployment_name, yaml_file, overwrite, format_):
    """
    Create a new deployment.

    Use `--overwrite` flag to update the deployment if it already exists.

    \b
    Define the deployment parameters using a yaml file.
    For example:
    ```
    deployment_name: my-deployment-name
    deployment_description: Deployment created via command line.
    deployment_labels:
      my-key-1: my-label-1
      my-key-2: my-label-2
    deployment_supports_request_format: true
    input_type: structured
    input_fields:
      - name: param1
        data_type: int
      - name: param2
        data_type: string
    output_type: plain
    ```

    The deployment name can either be passed as argument or specified inside the yaml
    file. If it is both passed as argument and specified inside the yaml file, the value
    passed as argument is used.

    Possible input/output types: [structured, plain]. Possible data_types: [int,
    string, double, bool, dict, file, array_string, array_int, array_double, array_file].
    """

    project_name = get_current_project(error=True)

    yaml_content = read_yaml(yaml_file)
    client = init_client()

    assert "deployment_name" in yaml_content or deployment_name, (
        "Please, specify the deployment name in either the yaml file or as a command argument"
    )

    kwargs = define_deployment(fields={"deployment_name": deployment_name}, yaml_content=yaml_content)
    deployment_name = kwargs["name"]

    existing_deployment = None
    if overwrite:
        try:
            existing_deployment = client.deployments_get(project_name=project_name, deployment_name=deployment_name)
        except api.exceptions.ApiException:
            # Do nothing if deployment doesn't exist
            pass

    if existing_deployment:
        deployment = api.DeploymentUpdate(
            **{k: kwargs[k] for k in DEPLOYMENT_UPDATE_FIELDS if kwargs.get(k, None) is not None}
        )
        response = client.deployments_update(
            project_name=project_name, deployment_name=deployment_name, data=deployment
        )
    else:
        deployment = api.DeploymentCreate(**{k: kwargs[k] for k in DEPLOYMENT_CREATE_FIELDS if k in kwargs})
        response = client.deployments_create(project_name=project_name, data=deployment)

    client.api_client.close()

    print_item(
        item=response,
        row_attrs=LIST_ITEMS,
        required_front=["id", *DEPLOYMENT_DETAILS],
        optional=DEPLOYMENT_DETAILS_OPTIONAL,
        required_end=["creation_date", "last_updated"],
        rename=DEPLOYMENT_FIELDS_RENAMED,
        fmt=format_,
    )


@commands.command(name="update", short_help="Update a deployment")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.DEPLOYMENT_NAME_UPDATE
@options.VERSION_DEFAULT_UPDATE
@options.DEPLOYMENT_YAML_FILE_OPTIONAL
@options.QUIET
def deployments_update(deployment_name, new_name, default_version, yaml_file, quiet):
    """
    Update a deployment.

    It is possible to define the updated parameter values using a yaml file. Or provide the `<new_name>` or
    `<default_version>` directly as command options. When both a yaml file and command options are given, the command
    options are prioritized over the yaml content.

    \b
    For example:
    ```
    deployment_name: new-name
    deployment_description: Deployment created via command line.
    deployment_labels:
      my-key-1: my-label-1
      my-key-2: my-label-2
    deployment_supports_request_format: true
    input_fields:
      - name: param1
        data_type: int
      - name: param2
        data_type: string
    output_fields:
      - name: param1
        data_type: int
      - name: param2
        data_type: string
    default_version: v1
    ```
    """

    project_name = get_current_project(error=True)

    yaml_content = read_yaml(yaml_file)
    kwargs = define_deployment(
        fields={"deployment_name": new_name, "default_version": default_version},
        yaml_content=yaml_content,
        extra_yaml_fields=["default_version"],
    )

    deployment = api.DeploymentUpdate(
        **{k: kwargs[k] for k in DEPLOYMENT_UPDATE_FIELDS if kwargs.get(k, None) is not None}
    )

    client = init_client()
    client.deployments_update(project_name=project_name, deployment_name=deployment_name, data=deployment)
    client.api_client.close()

    if not quiet:
        click.echo("Deployment was successfully updated")


@commands.command(name="delete", short_help="Delete a deployment")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.ASSUME_YES
@options.QUIET
def deployments_delete(deployment_name, assume_yes, quiet):
    """
    Delete a deployment.
    """

    project_name = get_current_project(error=True)

    if assume_yes or click.confirm(
        f"Are you sure you want to delete deployment <{deployment_name}> of project <{project_name}>?"
    ):
        client = init_client()
        client.deployments_delete(project_name=project_name, deployment_name=deployment_name)
        client.api_client.close()

        if not quiet:
            click.echo("Deployment was successfully deleted")


# pylint: disable=too-many-arguments
@commands.command(name="package", short_help="Package deployment code")
@options.DEPLOYMENT_NAME_ZIP
@options.VERSION_NAME_ZIP
@options.PACKAGE_DIR
@options.DEPLOYMENT_ARCHIVE_OUTPUT
@options.IGNORE_FILE
@options.PATHS_ONLY
@options.ASSUME_YES
@options.QUIET
def deployments_package(
    deployment_name, version_name, directory, output_path, ignore_file, paths_only, assume_yes, quiet
):
    """
    Package code to a ZIP archive which is ready to be deployed.

    Please, specify the code `<directory>` that should be deployed. The files in this directory will be zipped.
    Subdirectories and files that shouldn't be contained in the archive can be specified in an ignore file, which is by
    default '.ubiops-ignore'. The structure of this file is assumed to be equal to the well-known .gitignore file.

    Use the `<output_path>` option to specify the output location of the archive file. If not specified,
    the current directory will be used. If the `<output_path>` is a directory, the archive will be saved as
    `[deployment_name]_[deployment_version]_[datetime.now()].zip`. Use the `<assume_yes>` option to overwrite
    without confirmation if file specified in `<output_path>` already exists.

    Use `<paths_only>` option to retrieve a list of file paths that would be contained in the ZIP instead of actually
    zipping. This is especially useful in combination with `git diff`. That way you can easily check for code changes to
    any of the files that would be part of the deployment package, respecting the given ignore file.
    """

    if not output_path:
        output_path = os.getcwd()

    output_path = os.path.abspath(output_path)

    ignore_file = DEFAULT_IGNORE_FILE if ignore_file is None else ignore_file
    prefix = f"{deployment_name}_{version_name}" if deployment_name and version_name else deployment_name

    if not assume_yes and os.path.exists(output_path) and os.path.isfile(output_path):
        click.confirm(f"File {output_path} already exists. Do you want to overwrite it?", abort=True)
        assume_yes = True

    if paths_only:
        paths = api.utils.list_files(directory=directory, ignore_filename=ignore_file)
        click.echo(" ".join(paths))
        return

    archive_path = zip_dir(
        directory=directory,
        output_path=output_path,
        ignore_filename=ignore_file,
        prefix=prefix,
        force=assume_yes,
    )
    if not quiet:
        click.echo(f"Created archive: {archive_path}")


@commands.command(name="upload", short_help="Upload a deployment package")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTION
@options.DEPLOYMENT_ARCHIVE_INPUT
@options.OVERWRITE
@options.PROGRESS_BAR
@options.QUIET
def deployments_upload(deployment_name, version_name, archive_path, overwrite, progress_bar, quiet):
    """
    Upload a deployment package archive file to a version of a deployment.

    Please, specify the deployment package `<archive_path>` that should be uploaded.
    Use the `<overwrite>` option to overwrite the deployment package on UbiOps if one already exists for this version.
    """

    project_name = get_current_project(error=True)

    client = init_client()
    current_version = client.deployment_versions_get(
        project_name=project_name, deployment_name=deployment_name, version=version_name
    )

    if overwrite or current_version.status == STATUS_UNAVAILABLE:
        client.revisions_file_upload(
            project_name=project_name,
            deployment_name=deployment_name,
            version=version_name,
            file=archive_path,
            _progress_bar=False if not archive_path else progress_bar,
        )
        client.api_client.close()

        if not quiet:
            click.echo("Deployment was successfully uploaded")
    else:
        client.api_client.close()
        raise UbiOpsException("A deployment package already exists for this deployment version")


@commands.command(name="download", short_help="Download a deployment package")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTION
@options.DEPLOYMENT_ARCHIVE_OUTPUT
@options.QUIET
def deployments_download(deployment_name, version_name, output_path, quiet):
    """
    Get the version of a deployment.

    The `<output_path>` option will be used as output location of the archive file. If not specified,
    the current directory will be used. If the `<output_path>` is a directory, the archive will be
    saved in `[deployment_name]_[deployment_version]_[datetime.now()].zip`.
    """

    if not output_path:
        output_path = "."

    project_name = get_current_project(error=True)

    client = init_client()
    version = client.deployment_versions_get(
        project_name=project_name, deployment_name=deployment_name, version=version_name
    )
    if not version.active_revision:
        raise UbiOpsException("No active revision available for this deployment")

    with client.revisions_file_download(
        project_name=project_name,
        deployment_name=deployment_name,
        version=version_name,
        revision_id=version.active_revision,
    ) as response:
        prefix = f"{deployment_name}_{version_name}" if deployment_name and version_name else deployment_name
        filename = default_zip_name(prefix=prefix)
        output_path = write_blob(response.read(), output_path, filename)
    client.api_client.close()

    if not quiet:
        click.echo(f"Archive stored in: {output_path}")


# pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-branches,too-many-locals,too-many-statements
@commands.command(name="deploy", short_help="Deploy a new version of a deployment")
@options.DEPLOYMENT_NAME_OVERRULE
@options.VERSION_NAME_OPTIONAL
@options.PACKAGE_DIR_OPTIONAL
@options.DEPLOYMENT_FILE
@options.IGNORE_FILE
@options.DEPLOYMENT_ARCHIVE_OUTPUT
@options.VERSION_YAML_FILE
@options.ENVIRONMENT
@options.ENVIRONMENT_TAG
@options.INSTANCE_TYPE
@options.INSTANCE_TYPE_GROUP_ID
@options.INSTANCE_TYPE_GROUP_NAME
@options.SCALING_STRATEGY
@options.MIN_INSTANCES
@options.MAX_INSTANCES
@options.INSTANCE_PROCESSES
@options.MAX_IDLE_TIME
@options.RETENTION_MODE
@options.RETENTION_TIME
@options.MAX_QUEUE_SIZE
@options.HEALTH_CHECK_PORT
@options.HEALTH_CHECK_PATH
@options.HEALTH_CHECK_TIMEOUT
@options.HEALTH_CHECK_INTERVAL
@options.HEALTH_CHECK_FAILURE_THRESHOLD
@options.VERSION_LABELS
@options.VERSION_DESCRIPTION
@options.OVERWRITE
@options.SET_DEFAULT
@options.SCALE_DOWN
@options.ASSUME_YES
@options.PROGRESS_BAR
@options.QUIET
def deployments_deploy(
    deployment_name,
    version_name,
    directory,
    output_path,
    yaml_file,
    overwrite,
    set_default,
    scale_down,
    assume_yes,
    progress_bar,
    quiet,
    **kwargs,
):
    """
    Deploy a new version of a deployment.

    For deployments that support request format, you can specify the code `<directory>` that should be deployed. The
    files in this directory will be zipped and uploaded. Subdirectories and files that shouldn't be contained in the
    archive file can be specified in an ignore file, which is by default '.ubiops-ignore'. The structure of this file
    is assumed to be equal to the well-known '.gitignore' file.
    It's also possible to skip `<directory>` and continue with an empty revision. In that case, we assume that your
    deployment code is part of your environment, e.g. custom docker image.

    If you want to store a local copy of the uploaded archive file, please use the `<output_path>` option.
    The `<output_path>` option will be used as output location of the archive file. If the `<output_path>` is a
    directory, the archive will be saved as `[deployment_name]_[deployment_version]_[datetime.now()].zip`. Use
    the `<assume_yes>` option to overwrite without confirmation if file specified in `<output_path>` already exists.

    \b
    It is possible to define the parameters using a yaml file.
    For example:
    ```
    deployment_name: my-deployment-name
    version_name: my-deployment-version
    version_description: Version created via command line.
    version_labels:
      my-key-1: my-label-1
      my-key-2: my-label-2
    environment_name: ubiops-ubuntu24-04-python3-13
    environment_tag: v1
    instance_type_group_name: 2048 MB + 0.5 vCPU
    scaling_strategy: default
    minimum_instances: 0
    maximum_instances: 1
    instance_processes: 1
    maximum_idle_time: 300
    request_retention_mode: none
    request_retention_time: 604800
    maximum_queue_size: 100000
    health_check:
      port: 8080
      path: "/status"
      timeout: 3
      interval: 5
      failure_threshold: 3
    ```

    Those parameters can also be provided as command options. If both a `<yaml_file>` is set and options are given,
    the options defined by `<yaml_file>` will be overwritten by the specified command options. The deployment name can
    either be passed as command argument or specified inside the yaml file using `<deployment_name>`.

    Use the `<set_default>` option to make the deployed version the default version of the deployment. In that case,
    the command waits until the environment and the revision have been built successfully, and only then sets the
    version as default version. Without `<set_default>`, the command doesn't wait for the version to be ready.

    Use the `<scale_down>` option to set the minimum number of instances of all other versions of the deployment to 0,
    such that they will scale down.
    """

    if not output_path:
        store_archive = False
        output_path = os.getcwd()
    else:
        store_archive = True

    output_path = os.path.abspath(output_path)
    directory = os.path.abspath(directory) if directory else directory

    project_name = get_current_project(error=True)

    yaml_content = read_yaml(yaml_file)

    assert "deployment_name" in yaml_content or deployment_name, (
        "Please, specify the deployment name in either the yaml file or as a command argument"
    )
    assert "version_name" in yaml_content or version_name, (
        "Please, specify the version name in either the yaml file or as a command option"
    )

    deployment_name = set_dict_default(deployment_name, yaml_content, "deployment_name")
    version_name = set_dict_default(version_name, yaml_content, "version_name")

    # Make yaml backwards compatible for environments
    if "environment" in yaml_content:
        yaml_content["environment_name"] = yaml_content.pop("environment")

    # Handle health check command options
    yaml_content = handle_health_check_input(yaml_content=yaml_content, command_options=kwargs)

    client = init_client()
    deployment = client.deployments_get(project_name=project_name, deployment_name=deployment_name)

    existing_version = None
    if overwrite:
        try:
            existing_version = client.deployment_versions_get(
                project_name=project_name, deployment_name=deployment_name, version=version_name
            )
        except api.exceptions.ApiException:
            # Do nothing if version doesn't exist
            pass

    kwargs = define_deployment_version(kwargs, yaml_content, extra_yaml_fields=["deployment_file", "ignore_file"])
    kwargs["ignore_file"] = DEFAULT_IGNORE_FILE if kwargs["ignore_file"] is None else kwargs["ignore_file"]

    prefix = f"{deployment_name}_{version_name}" if deployment_name and version_name else deployment_name

    if not assume_yes and os.path.exists(output_path) and os.path.isfile(output_path):
        click.confirm(f"File {output_path} already exists. Do you want to overwrite it?", abort=True)
        assume_yes = True

    archive_path = None
    if deployment.supports_request_format and directory:
        archive_path = zip_dir(
            directory=directory,
            output_path=output_path,
            ignore_filename=kwargs["ignore_file"],
            prefix=prefix,
            force=assume_yes,
        )

    try:
        has_uploaded_archives = False
        has_changed_fields = False

        if not (overwrite and existing_version):
            # Only use the fields given in keyword arguments when creating the deployment version
            version_fields = {}
            for k in DEPLOYMENT_VERSION_CREATE_FIELDS:
                if k in kwargs:
                    version_fields[k] = kwargs[k]

            version_fields = set_default_scaling_parameters(
                details=version_fields, supports_request_format=deployment.supports_request_format
            )

            version = api.DeploymentVersionCreate(version=version_name, **version_fields)
            client.deployment_versions_create(project_name=project_name, deployment_name=deployment_name, data=version)
        else:
            revisions = client.revisions_list(
                project_name=project_name, deployment_name=deployment_name, version=version_name
            )
            has_uploaded_archives = len(revisions) > 0

        if (
            not quiet
            and directory
            and files_present_in_dir(IMPLICIT_ENVIRONMENT_FILES, directory, kwargs["ignore_file"])
        ):
            click.secho(message="Warning: Implicit environment building is deprecated", fg="yellow")

        if overwrite and existing_version:
            kwargs = set_default_scaling_parameters(
                details=kwargs, supports_request_format=deployment.supports_request_format, update=True
            )
            has_changed_fields = update_existing_deployment_version(
                client, project_name, deployment_name, version_name, existing_version, kwargs
            )

        has_changed_env_vars = update_deployment_file(
            client, project_name, deployment_name, version_name, kwargs["deployment_file"]
        )

        if has_uploaded_archives and (has_changed_fields or has_changed_env_vars):
            # Wait for changes being applied
            if not quiet:
                click.echo(f"Waiting for changes to take effect... This takes {UPDATE_TIME} seconds.")
            sleep(UPDATE_TIME)

        revision_id = None
        if deployment.supports_request_format:
            revision_id = client.revisions_file_upload(
                project_name=project_name,
                deployment_name=deployment_name,
                version=version_name,
                file=archive_path,
                _progress_bar=False if not archive_path else progress_bar,
            ).revision

        if set_default:
            api.utils.wait_for.wait_for_deployment_version(
                client=client.api_client,
                project_name=project_name,
                deployment_name=deployment_name,
                version=version_name,
                revision_id=revision_id,
                quiet=quiet,
            )
            client.deployments_update(
                project_name=project_name,
                deployment_name=deployment_name,
                data=api.DeploymentUpdate(default_version=version_name),
            )
            if not quiet:
                click.echo(f"Version <{version_name}> is set as default version")

        if scale_down:
            scaled_down_versions = []
            for other_version in client.deployment_versions_list(
                project_name=project_name, deployment_name=deployment_name
            ):
                if other_version.version != version_name and other_version.minimum_instances:
                    client.deployment_versions_update(
                        project_name=project_name,
                        deployment_name=deployment_name,
                        version=other_version.version,
                        data=api.DeploymentVersionUpdate(minimum_instances=0),
                    )
                    scaled_down_versions.append(other_version.version)
            if not quiet and scaled_down_versions:
                click.echo(f"Scaled down version(s): {', '.join(scaled_down_versions)}")

        client.api_client.close()
    except Exception as e:
        if archive_path and os.path.isfile(archive_path) and not store_archive:
            os.remove(archive_path)
        client.api_client.close()
        raise e

    if archive_path and os.path.isfile(archive_path):
        if store_archive:
            if not quiet:
                click.echo(f"Created archive: {archive_path}")
        else:
            os.remove(archive_path)

    if not quiet:
        click.echo("Deployment was successfully deployed")


@commands.group(name="requests", short_help="Manage your deployment requests")
def requests():
    """
    Manage your deployment requests.
    """

    return


# pylint: disable=too-many-arguments,too-many-branches
@requests.command(name="create", short_help="Create deployment request")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTIONAL
@options.REQUEST_BATCH
@options.REQUEST_DATA_MULTI
@options.REQUEST_DATA_FILE
@options.REQUEST_TIMEOUT
@options.REQUESTS_FORMATS
def requests_create(deployment_name, version_name, batch, data, json_file, timeout, format_):
    """
    Create a deployment request and retrieve request IDs to collect the results later.
    Use the option `timeout` to specify the timeout of the request. The minimum value is 10 seconds. The maximum value
    is 3600 (1 hour) for direct (synchronous) requests and 345600 (96 hours) for batch (asynchronous) requests.
    The default value is 300 (5 minutes) for direct requests and 14400 (4 hours) for batch requests.

    Use the version option to make a request to a specific deployment version:
    `ubiops deployments requests create <my-deployment> -v <my-version> --data <input>`

    If not specified, a request is made to the default version:
    `ubiops deployments requests create <my-deployment> --data <input>`

    Use `--batch` to make an asynchronous batch request:
    `ubiops deployments requests create <my-deployment> --batch --data <input>`

    Multiple data inputs can be specified at once and send as batch by using the '--data' option multiple times:
    `ubiops deployments requests create <my-deployment> --batch --data <input-1> --data <input-2> --data <input-3>`

    For structured input, specify data input as JSON formatted string. For example:
    `ubiops deployments requests create <my-deployment> --data "{\\"param1\\": 1, \\"param2\\": \\"two\\"}"`
    """

    data = list(data)

    project_name = get_current_project(error=True)

    client = init_client()
    deployment = client.deployments_get(project_name=project_name, deployment_name=deployment_name)

    if json_file and data:
        raise UbiOpsException("Specify data either using the <data> or <json_file> option, not both")

    if json_file:
        input_data = read_json(json_file)
        if not isinstance(input_data, list):
            input_data = [input_data]

    elif data:
        if deployment.input_type == STRUCTURED_TYPE:
            input_data = []
            for data_item in data:
                input_data.append(parse_json(data_item))
        else:
            input_data = data

    else:
        raise UbiOpsException("Missing option <data> or <json_file>")

    params = {"project_name": project_name, "deployment_name": deployment_name}
    if timeout is not None:
        params["timeout"] = timeout
    if version_name is not None:
        params["version"] = version_name

    if batch:
        if version_name is not None:
            response = getattr(client, "batch_deployment_version_requests_create")(**params, data=input_data)
        else:
            response = getattr(client, "batch_deployment_requests_create")(**params, data=input_data)

    else:
        # We don't support list input for plain type, create the requests one by one
        if deployment.input_type == STRUCTURED_TYPE:
            input_data = [input_data]

        response = []
        for item in input_data:
            for streaming_update in api.utils.stream_deployment_request(
                client=client.api_client, data=item, full_response=True, **params
            ):
                if isinstance(streaming_update, str):
                    # Immediately show streaming updates
                    click.echo(streaming_update)
                else:
                    # Keep the final result to display in the correct format
                    response.append(streaming_update)

    client.api_client.close()

    if format_ == "reference":
        click.echo(format_requests_reference(response))
    elif format_ == "oneline":
        click.echo(format_requests_oneline(response))
    elif format_ == "json":
        click.echo(format_json(response, skip_attributes=["success"]))
    else:
        click.echo(format_requests_reference(response))


@requests.command(name="get", short_help="Get deployment request")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTIONAL
@options.REQUEST_ID_MULTI
@options.REQUESTS_FORMATS
def requests_get(deployment_name, version_name, request_id, format_):
    """
    Get one or more deployment requests.
    Deployment requests are only stored for deployment versions with `request_retention_mode` 'full' or 'metadata'.

    Use the version option to get a request for a specific deployment version.
    If not specified, the request is retrieved for the default version.

    Multiple request ids can be specified at once by using the '-id' options multiple times:
    `ubiops deployments requests get <my-deployment> -v <my-version> -id <id-1> -id <id-2> -id <id-3>`
    """

    request_ids = list(request_id)

    project_name = get_current_project(error=True)

    client = init_client()
    if version_name is not None:
        response = client.deployment_version_requests_batch_get(
            project_name=project_name, deployment_name=deployment_name, version=version_name, data=request_ids
        )
    else:
        response = client.deployment_requests_batch_get(
            project_name=project_name, deployment_name=deployment_name, data=request_ids
        )
    client.api_client.close()

    # Fields request_data and result are deprecated for requests GET
    if format_ == "reference":
        click.echo(format_requests_reference(response, skip_attributes=["request_data", "result"]))
    elif format_ == "oneline":
        click.echo(format_requests_oneline(response, skip_attributes=["request_data", "result"]))
    elif format_ == "json":
        click.echo(format_json(response, skip_attributes=["success", "request_data", "result"]))
    else:
        click.echo(format_requests_reference(response, skip_attributes=["request_data", "result"]))


@requests.command(name="list", short_help="List deployment requests")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTIONAL
@options.OFFSET
@options.REQUEST_LIMIT
@options.REQUEST_FILTER_STATUS
@options.REQUEST_FILTER_START_DATE
@options.REQUEST_FILTER_END_DATE
@options.REQUEST_FILTER_SEARCH_ID
@options.LIST_FORMATS
def requests_list(deployment_name, version_name, limit, format_, **kwargs):
    """
    List deployment requests.
    Deployment requests are only stored for deployment versions with `request_retention_mode` 'full' or 'metadata'.

    Use the version option to list the requests for a specific deployment version.
    If not specified, the requests are listed for the default version.
    """

    list_requests(
        object_type="deployment",
        object_name=deployment_name,
        version_name=version_name,
        limit=limit,
        format_=format_,
        **kwargs,
    )


@requests.command(name="input", short_help="Get deployment request input")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTIONAL
@options.REQUEST_ID
@options.INPUT_OUTPUT_DOWNLOAD_PATH
@options.ASSUME_YES
def requests_input(deployment_name, version_name, request_id, output_path, assume_yes):
    """
    Get the input data of a deployment request.
    Data is only stored for deployment versions with `request_retention_mode` 'full'.

    Use the version option to get the input data for a request of a specific deployment version.
    If not specified, the input data is retrieved for the default version.
    """

    get_request_input_output(
        data_type="input",
        object_type="deployment",
        object_name=deployment_name,
        version_name=version_name,
        request_id=request_id,
        output_path=output_path,
        assume_yes=assume_yes,
    )


@requests.command(name="output", short_help="Get deployment request output")
@options.DEPLOYMENT_NAME_ARGUMENT
@options.VERSION_NAME_OPTIONAL
@options.REQUEST_ID
@options.INPUT_OUTPUT_DOWNLOAD_PATH
@options.ASSUME_YES
def requests_output(deployment_name, version_name, request_id, output_path, assume_yes):
    """
    Get the output data of a deployment request.
    Data is only stored for deployment versions with `request_retention_mode` 'full'.

    Use the version option to get the output data for a request of a specific deployment version.
    If not specified, the output data is retrieved for the default version.
    """

    get_request_input_output(
        data_type="output",
        object_type="deployment",
        object_name=deployment_name,
        version_name=version_name,
        request_id=request_id,
        output_path=output_path,
        assume_yes=assume_yes,
    )
