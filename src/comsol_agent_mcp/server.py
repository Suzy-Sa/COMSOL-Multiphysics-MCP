"""Unified COMSOL Multiphysics MCP server."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence, Union

from mcp.server.fastmcp import FastMCP

from . import audit
from .assistants import modeling_assistant
from .backends import gui_backend, mph_backend
from .knowledge import embedded
from .knowledge import retriever
from .state import get_default_backend, set_default_backend
from .tools import boundary as boundary_tools
from .tools import geometry as geometry_tools
from .tools import materials as material_tools
from .tools import mesh as mesh_tools
from .tools import physics as physics_tools
from .tools import plot as plot_tools
from .tools import results as results_tools
from .tools import selection as selection_tools
from .tools import study as study_tools
from .tools import templates as template_tools
from .validators import model_validator
from .workflows import manager as workflow_manager

mcp = FastMCP("COMSOL Multiphysics MCP")


def mcp_tool(*args: Any, **kwargs: Any):
    """Register an MCP tool with in-memory call auditing."""

    def decorator(fn):
        return mcp.tool(*args, **kwargs)(audit.audit_tool(fn.__name__)(fn))

    return decorator


@mcp_tool()
def backend_status() -> dict:
    """Return availability and status for mph, GUI, RAG, and default backend."""
    rag = retriever.rag_status()
    return {
        "success": True,
        "default_backend": get_default_backend(),
        "mph_available": mph_backend.is_available(),
        "mph_status": mph_backend.mph_status(),
        "gui_available": gui_backend.is_available(),
        "gui_status": gui_backend.status(),
        "rag_available": rag.get("all_deps_installed", False),
        "rag_status": rag,
    }


@mcp_tool()
def backend_set_default(backend: str = "mph") -> dict:
    """Set default backend to mph or gui."""
    return set_default_backend(backend)


@mcp_tool()
def mcp_call_stats() -> dict:
    """Return in-memory MCP tool call counts and success rates."""
    return audit.stats()


@mcp_tool()
def mcp_call_recent(limit: int = 20) -> dict:
    """Return recent MCP tool calls from this server process."""
    return audit.recent(limit=limit)


@mcp_tool()
def mcp_call_reset() -> dict:
    """Reset in-memory MCP tool call counters for a clean test run."""
    return audit.reset()


@mcp_tool()
def mph_start(cores: Optional[int] = None, version: Optional[str] = None) -> dict:
    """Start a local COMSOL mph session."""
    return mph_backend.mph_start(cores=cores, version=version)


@mcp_tool()
def mph_start_async(cores: Optional[int] = None, version: Optional[str] = None) -> dict:
    """Start a local COMSOL mph session in the background."""
    return mph_backend.mph_start_async(cores=cores, version=version)


@mcp_tool()
def mph_start_status(task_id: Optional[str] = None) -> dict:
    """Return background COMSOL startup status."""
    return mph_backend.mph_start_status(task_id=task_id)


@mcp_tool()
def mph_cancel_start(task_id: Optional[str] = None) -> dict:
    """Request cancellation of a background COMSOL startup task."""
    return mph_backend.mph_cancel_start(task_id=task_id)


@mcp_tool()
def mph_connect(port: int, host: str = "localhost") -> dict:
    """Connect to a COMSOL server through mph."""
    return mph_backend.mph_connect(port=port, host=host)


@mcp_tool()
def mph_status() -> dict:
    """Return mph session status."""
    return mph_backend.mph_status()


@mcp_tool()
def mph_disconnect() -> dict:
    """Clear models from the mph session."""
    return mph_backend.mph_disconnect()


@mcp_tool()
def model_create(name: Optional[str] = None) -> dict:
    """Create a new COMSOL model through mph."""
    return mph_backend.model_create(name=name)


@mcp_tool()
def model_load(file_path: str) -> dict:
    """Load a .mph model through mph."""
    return mph_backend.model_load(file_path=file_path)


@mcp_tool()
def model_save(file_path: Optional[str] = None) -> dict:
    """Save the current mph model."""
    return mph_backend.model_save(file_path=file_path)


@mcp_tool()
def model_save_version(description: Optional[str] = None) -> dict:
    """Save timestamped and latest copies of the current mph model."""
    return mph_backend.model_save_version(description=description)


@mcp_tool()
def model_list() -> dict:
    """List models tracked by the mph backend."""
    return mph_backend.model_list()


@mcp_tool()
def model_inspect() -> dict:
    """Inspect current model structure."""
    return mph_backend.model_inspect()


@mcp_tool()
def param_set(name: str, value: str, description: Optional[str] = None) -> dict:
    """Set a global parameter on the current mph model."""
    return mph_backend.param_set(name=name, value=value, description=description)


@mcp_tool()
def param_get(name: str, evaluate: bool = False) -> dict:
    """Get a global parameter from the current mph model."""
    return mph_backend.param_get(name=name, evaluate=evaluate)


@mcp_tool()
def param_list(evaluate: bool = False) -> dict:
    """List global parameters on the current mph model."""
    return mph_backend.param_list(evaluate=evaluate)


@mcp_tool()
def param_remove(name: str) -> dict:
    """Remove a global parameter using the COMSOL Java API via mph."""
    return mph_backend.param_remove(name=name)


@mcp_tool()
def model_create_component(component_name: str = "comp1") -> dict:
    """Create a component for geometry, materials, physics, and mesh."""
    return geometry_tools.model_create_component(component_name=component_name)


@mcp_tool()
def component_list() -> dict:
    """List components in the current model."""
    return geometry_tools.component_list()


@mcp_tool()
def geometry_list(component_name: Optional[str] = None) -> dict:
    """List geometry sequences."""
    return geometry_tools.geometry_list(component_name=component_name)


@mcp_tool()
def geometry_create(geometry_name: str = "geom1", space_dimension: int = 3, component_name: str = "comp1") -> dict:
    """Create a geometry sequence."""
    return geometry_tools.geometry_create(geometry_name=geometry_name, space_dimension=space_dimension, component_name=component_name)


@mcp_tool()
def geometry_add_block(
    position: Sequence[Union[str, int, float]] = ("0", "0", "0"),
    size: Sequence[Union[str, int, float]] = ("1", "1", "1"),
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
) -> dict:
    """Add a 3D block."""
    return geometry_tools.geometry_add_block(position=position, size=size, geometry_name=geometry_name, component_name=component_name, feature_name=feature_name)


@mcp_tool()
def geometry_add_cylinder(
    position: Sequence[Union[str, int, float]] = ("0", "0", "0"),
    radius: Union[str, int, float] = "0.5",
    height: Union[str, int, float] = "1",
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
) -> dict:
    """Add a 3D cylinder."""
    return geometry_tools.geometry_add_cylinder(
        position=position,
        radius=radius,
        height=height,
        geometry_name=geometry_name,
        component_name=component_name,
        feature_name=feature_name,
    )


@mcp_tool()
def geometry_add_sphere(
    position: Sequence[Union[str, int, float]] = ("0", "0", "0"),
    radius: Union[str, int, float] = "0.5",
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
) -> dict:
    """Add a 3D sphere."""
    return geometry_tools.geometry_add_sphere(position=position, radius=radius, geometry_name=geometry_name, component_name=component_name, feature_name=feature_name)


@mcp_tool()
def geometry_add_rectangle(
    position: Sequence[Union[str, int, float]] = ("0", "0"),
    size: Sequence[Union[str, int, float]] = ("1", "1"),
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
) -> dict:
    """Add a 2D rectangle."""
    return geometry_tools.geometry_add_rectangle(position=position, size=size, geometry_name=geometry_name, component_name=component_name, feature_name=feature_name)


@mcp_tool()
def geometry_add_circle(
    position: Sequence[Union[str, int, float]] = ("0", "0"),
    radius: Union[str, int, float] = "0.5",
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
) -> dict:
    """Add a 2D circle."""
    return geometry_tools.geometry_add_circle(position=position, radius=radius, geometry_name=geometry_name, component_name=component_name, feature_name=feature_name)


@mcp_tool()
def geometry_boolean_union(
    input_objects: Sequence[str],
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
    keep_interior_boundaries: bool = True,
) -> dict:
    """Create a geometry Boolean union."""
    return geometry_tools.geometry_boolean_union(
        input_objects=input_objects,
        geometry_name=geometry_name,
        component_name=component_name,
        feature_name=feature_name,
        keep_interior_boundaries=keep_interior_boundaries,
    )


@mcp_tool()
def geometry_boolean_difference(
    input_objects: Sequence[str],
    objects_to_subtract: Sequence[str],
    geometry_name: str = "geom1",
    component_name: str = "comp1",
    feature_name: Optional[str] = None,
    keep_interior_boundaries: bool = True,
) -> dict:
    """Create a geometry Boolean difference."""
    return geometry_tools.geometry_boolean_difference(
        input_objects=input_objects,
        objects_to_subtract=objects_to_subtract,
        geometry_name=geometry_name,
        component_name=component_name,
        feature_name=feature_name,
        keep_interior_boundaries=keep_interior_boundaries,
    )


@mcp_tool()
def geometry_import(file_path: str, geometry_name: str = "geom1", component_name: str = "comp1", feature_name: Optional[str] = None) -> dict:
    """Import CAD/mesh geometry."""
    return geometry_tools.geometry_import(file_path=file_path, geometry_name=geometry_name, component_name=component_name, feature_name=feature_name)


@mcp_tool()
def geometry_build(geometry_name: str = "geom1", component_name: str = "comp1") -> dict:
    """Build geometry."""
    return geometry_tools.geometry_build(geometry_name=geometry_name, component_name=component_name)


@mcp_tool()
def geometry_list_features(geometry_name: str = "geom1", component_name: str = "comp1") -> dict:
    """List geometry features."""
    return geometry_tools.geometry_list_features(geometry_name=geometry_name, component_name=component_name)


@mcp_tool()
def geometry_get_entity_counts(geometry_name: str = "geom1", component_name: str = "comp1", build_first: bool = False) -> dict:
    """Return geometry entity counts for domain/boundary selection."""
    return geometry_tools.geometry_get_entity_counts(geometry_name=geometry_name, component_name=component_name, build_first=build_first)


@mcp_tool()
def selection_list(component_name: str = "comp1") -> dict:
    """List component named selections."""
    return selection_tools.selection_list(component_name=component_name)


@mcp_tool()
def selection_create_explicit(
    selection_name: Optional[str] = None,
    entity_dimension: int = 2,
    entities: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    tag: Optional[str] = None,
    label: Optional[str] = None,
) -> dict:
    """Create an explicit named selection."""
    return selection_tools.selection_create_explicit(
        selection_name=selection_name,
        entity_dimension=entity_dimension,
        entities=entities,
        component_name=component_name,
        tag=tag,
        label=label,
    )


@mcp_tool()
def selection_create_box(
    selection_name: Optional[str] = None,
    entity_dimension: int = 2,
    xmin: Union[str, int, float] = "-inf",
    xmax: Union[str, int, float] = "inf",
    ymin: Union[str, int, float] = "-inf",
    ymax: Union[str, int, float] = "inf",
    zmin: Union[str, int, float] = "-inf",
    zmax: Union[str, int, float] = "inf",
    component_name: str = "comp1",
    tag: Optional[str] = None,
    label: Optional[str] = None,
) -> dict:
    """Create a box named selection."""
    return selection_tools.selection_create_box(
        selection_name=selection_name,
        entity_dimension=entity_dimension,
        xmin=xmin,
        xmax=xmax,
        ymin=ymin,
        ymax=ymax,
        zmin=zmin,
        zmax=zmax,
        component_name=component_name,
        tag=tag,
        label=label,
    )


@mcp_tool()
def selection_create_cylinder(
    selection_name: Optional[str] = None,
    entity_dimension: int = 2,
    axis: str = "z",
    radius: Union[str, int, float] = "1",
    x: Union[str, int, float] = "0",
    y: Union[str, int, float] = "0",
    zmin: Union[str, int, float] = "-inf",
    zmax: Union[str, int, float] = "inf",
    component_name: str = "comp1",
    tag: Optional[str] = None,
    label: Optional[str] = None,
) -> dict:
    """Create a cylinder named selection."""
    return selection_tools.selection_create_cylinder(
        selection_name=selection_name,
        entity_dimension=entity_dimension,
        axis=axis,
        radius=radius,
        x=x,
        y=y,
        zmin=zmin,
        zmax=zmax,
        component_name=component_name,
        tag=tag,
        label=label,
    )


@mcp_tool()
def selection_inspect_entities(selection_tag: str, component_name: str = "comp1") -> dict:
    """Inspect entities resolved by a named selection."""
    return selection_tools.selection_inspect_entities(selection_tag=selection_tag, component_name=component_name)


@mcp_tool()
def material_list(component_name: Optional[str] = None) -> dict:
    """List materials."""
    return material_tools.material_list(component_name=component_name)


@mcp_tool()
def material_create_blank(material_name: str, component_name: str = "comp1", tag: Optional[str] = None) -> dict:
    """Create a blank material."""
    return material_tools.material_create_blank(material_name=material_name, component_name=component_name, tag=tag)


@mcp_tool()
def material_create_common(
    material_key: str,
    component_name: str = "comp1",
    tag: Optional[str] = None,
    domains: Optional[Sequence[int]] = None,
) -> dict:
    """Create a local common material preset such as air, water, copper, silicon, or aluminum."""
    return material_tools.material_create_common(material_key=material_key, component_name=component_name, tag=tag, domains=domains)


@mcp_tool()
def material_set_property(
    material_tag: str,
    properties: Optional[dict[str, Any]] = None,
    property_name: Optional[str] = None,
    value: Optional[Any] = None,
    component_name: str = "comp1",
) -> dict:
    """Set material properties."""
    return material_tools.material_set_property(
        material_tag=material_tag,
        properties=properties,
        property_name=property_name,
        value=value,
        component_name=component_name,
    )


@mcp_tool()
def material_assign_domains(material_tag: str, domains: Sequence[int], component_name: str = "comp1") -> dict:
    """Assign material to domains."""
    return material_tools.material_assign_domains(material_tag=material_tag, domains=domains, component_name=component_name)


@mcp_tool()
def material_info(material_tag: str, component_name: str = "comp1") -> dict:
    """Return material metadata."""
    return material_tools.material_info(material_tag=material_tag, component_name=component_name)


@mcp_tool()
def physics_get_available_interfaces() -> dict:
    """Return supported physics helper mappings and Java API type identifiers."""
    return physics_tools.physics_get_available()


@mcp_tool()
def physics_list(component_name: Optional[str] = None) -> dict:
    """List physics interfaces."""
    return physics_tools.physics_list(component_name=component_name)


@mcp_tool()
def physics_add(
    physics_type: str,
    tag: Optional[str] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
    domains: Optional[Sequence[int]] = None,
    label: Optional[str] = None,
) -> dict:
    """Add a physics interface."""
    return physics_tools.physics_add(
        physics_type=physics_type,
        tag=tag,
        component_name=component_name,
        geometry_name=geometry_name,
        domains=domains,
        label=label,
    )


@mcp_tool()
def physics_add_electrostatics(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
) -> dict:
    """Add Electrostatics physics."""
    return physics_tools.physics_add_electrostatics(domains=domains, component_name=component_name, geometry_name=geometry_name)


@mcp_tool()
def physics_add_heat_transfer(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
) -> dict:
    """Add Heat Transfer physics."""
    return physics_tools.physics_add_heat_transfer(domains=domains, component_name=component_name, geometry_name=geometry_name)


@mcp_tool()
def physics_add_laminar_flow(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
) -> dict:
    """Add Laminar Flow physics."""
    return physics_tools.physics_add_laminar_flow(domains=domains, component_name=component_name, geometry_name=geometry_name)


@mcp_tool()
def physics_add_solid_mechanics(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
) -> dict:
    """Add Solid Mechanics physics."""
    return physics_tools.physics_add_solid_mechanics(domains=domains, component_name=component_name, geometry_name=geometry_name)


@mcp_tool()
def physics_add_magnetic_fields(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
) -> dict:
    """Add Magnetic Fields physics using the ACDC InductionCurrents interface."""
    return physics_tools.physics_add_magnetic_fields(domains=domains, component_name=component_name, geometry_name=geometry_name)


@mcp_tool()
def physics_add_general_form_pde(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
    tag: str = "g",
) -> dict:
    """Add General Form PDE physics."""
    return physics_tools.physics_add_general_form_pde(domains=domains, component_name=component_name, geometry_name=geometry_name, tag=tag)


@mcp_tool()
def physics_add_darcy_law(
    domains: Optional[Sequence[int]] = None,
    component_name: str = "comp1",
    geometry_name: str = "geom1",
    tag: str = "dl",
) -> dict:
    """Add Darcy's Law physics."""
    return physics_tools.physics_add_darcy_law(domains=domains, component_name=component_name, geometry_name=geometry_name, tag=tag)


@mcp_tool()
def darcy_set_porous_medium_properties(
    physics_tag: str = "dl",
    domains: Optional[Sequence[int]] = None,
    permeability: Optional[Any] = None,
    porosity: Optional[Any] = None,
    dynamic_viscosity: Optional[Any] = None,
    density: Optional[Any] = None,
    component_name: Optional[str] = None,
) -> dict:
    """Set Darcy porous medium properties on physics features."""
    return physics_tools.darcy_set_porous_medium_properties(
        physics_tag=physics_tag,
        domains=domains,
        permeability=permeability,
        porosity=porosity,
        dynamic_viscosity=dynamic_viscosity,
        density=density,
        component_name=component_name,
    )


@mcp_tool()
def heat_transfer_add_heat_source(
    physics_tag: str = "ht",
    domains: Optional[Sequence[int]] = None,
    heat_source: Any = "ec.Qrh",
    feature_tag: Optional[str] = None,
    component_name: Optional[str] = None,
) -> dict:
    """Add a domain heat source to Heat Transfer physics."""
    return physics_tools.heat_transfer_add_heat_source(
        physics_tag=physics_tag,
        domains=domains,
        heat_source=heat_source,
        feature_tag=feature_tag,
        component_name=component_name,
    )


@mcp_tool()
def multiphysics_list(component_name: str = "comp1") -> dict:
    """List multiphysics couplings."""
    return physics_tools.multiphysics_list(component_name=component_name)


@mcp_tool()
def multiphysics_add(
    coupling_type: str,
    tag: Optional[str] = None,
    component_name: str = "comp1",
    physics_tags: Optional[Sequence[str]] = None,
) -> dict:
    """Add a multiphysics coupling."""
    return physics_tools.multiphysics_add(coupling_type=coupling_type, tag=tag, component_name=component_name, physics_tags=physics_tags)


@mcp_tool()
def multiphysics_add_electromagnetic_heating(electric_physics: str = "ec", heat_physics: str = "ht", component_name: str = "comp1") -> dict:
    """Add electromagnetic/Joule heating multiphysics coupling if available."""
    return physics_tools.multiphysics_add_electromagnetic_heating(electric_physics=electric_physics, heat_physics=heat_physics, component_name=component_name)


@mcp_tool()
def physics_list_features(physics_tag: str, component_name: Optional[str] = None) -> dict:
    """List features under a physics interface."""
    return physics_tools.physics_list_features(physics_tag=physics_tag, component_name=component_name)


@mcp_tool()
def physics_feature_info(physics_tag: str, feature_tag: str, component_name: Optional[str] = None) -> dict:
    """Inspect a physics feature, including COMSOL property names where available."""
    return physics_tools.physics_feature_info(physics_tag=physics_tag, feature_tag=feature_tag, component_name=component_name)


@mcp_tool()
def physics_remove(physics_tag: str, component_name: str = "comp1") -> dict:
    """Remove a physics interface."""
    return physics_tools.physics_remove(physics_tag=physics_tag, component_name=component_name)


@mcp_tool()
def boundary_get_presets() -> dict:
    """Return built-in boundary condition presets."""
    return boundary_tools.boundary_get_presets()


@mcp_tool()
def boundary_add_condition(
    physics_tag: str,
    condition_type: str,
    boundaries: Optional[Sequence[int]] = None,
    properties: Optional[dict[str, Any]] = None,
    feature_tag: Optional[str] = None,
    component_name: Optional[str] = None,
    named_selection: Optional[str] = None,
) -> dict:
    """Add a boundary condition to a physics interface."""
    return boundary_tools.boundary_add_condition(
        physics_tag=physics_tag,
        condition_type=condition_type,
        boundaries=boundaries,
        properties=properties,
        feature_tag=feature_tag,
        component_name=component_name,
        named_selection=named_selection,
    )


@mcp_tool()
def boundary_add_preset(
    preset_name: str,
    boundaries: Optional[Sequence[int]] = None,
    properties: Optional[dict[str, Any]] = None,
    feature_tag: Optional[str] = None,
    component_name: Optional[str] = None,
    named_selection: Optional[str] = None,
) -> dict:
    """Add a built-in boundary condition preset."""
    return boundary_tools.boundary_add_preset(
        preset_name=preset_name,
        boundaries=boundaries,
        properties=properties,
        feature_tag=feature_tag,
        component_name=component_name,
        named_selection=named_selection,
    )


@mcp_tool()
def boundary_list_conditions(physics_tag: str, component_name: Optional[str] = None) -> dict:
    """List physics features/boundary conditions."""
    return boundary_tools.boundary_list_conditions(physics_tag=physics_tag, component_name=component_name)


@mcp_tool()
def boundary_remove_condition(physics_tag: str, feature_tag: str, component_name: Optional[str] = None) -> dict:
    """Remove a boundary condition."""
    return boundary_tools.boundary_remove_condition(physics_tag=physics_tag, feature_tag=feature_tag, component_name=component_name)


@mcp_tool()
def mesh_list(component_name: Optional[str] = None) -> dict:
    """List mesh sequences."""
    return mesh_tools.mesh_list(component_name=component_name)


@mcp_tool()
def mesh_create(mesh_name: str = "mesh1", component_name: str = "comp1") -> dict:
    """Create a mesh sequence."""
    return mesh_tools.mesh_create(mesh_name=mesh_name, component_name=component_name)


@mcp_tool()
def mesh_add_size(
    mesh_name: str = "mesh1",
    component_name: str = "comp1",
    feature_tag: Optional[str] = None,
    size: str = "normal",
    custom_properties: Optional[dict[str, Any]] = None,
    domains: Optional[Sequence[int]] = None,
) -> dict:
    """Add mesh size control."""
    return mesh_tools.mesh_add_size(
        mesh_name=mesh_name,
        component_name=component_name,
        feature_tag=feature_tag,
        size=size,
        custom_properties=custom_properties,
        domains=domains,
    )


@mcp_tool()
def mesh_add_free_tetrahedral(
    mesh_name: str = "mesh1",
    component_name: str = "comp1",
    feature_tag: Optional[str] = None,
    domains: Optional[Sequence[int]] = None,
) -> dict:
    """Add free tetrahedral mesh feature."""
    return mesh_tools.mesh_add_free_tetrahedral(mesh_name=mesh_name, component_name=component_name, feature_tag=feature_tag, domains=domains)


@mcp_tool()
def mesh_add_free_triangular(
    mesh_name: str = "mesh1",
    component_name: str = "comp1",
    feature_tag: Optional[str] = None,
    domains: Optional[Sequence[int]] = None,
) -> dict:
    """Add free triangular mesh feature."""
    return mesh_tools.mesh_add_free_triangular(mesh_name=mesh_name, component_name=component_name, feature_tag=feature_tag, domains=domains)


@mcp_tool()
def mesh_build(mesh_name: str = "mesh1", component_name: str = "comp1") -> dict:
    """Build mesh."""
    return mesh_tools.mesh_build(mesh_name=mesh_name, component_name=component_name)


@mcp_tool()
def mesh_info(mesh_name: str = "mesh1", component_name: str = "comp1") -> dict:
    """Return mesh information."""
    return mesh_tools.mesh_info(mesh_name=mesh_name, component_name=component_name)


@mcp_tool()
def study_list() -> dict:
    """List studies."""
    return study_tools.study_list()


@mcp_tool()
def study_create(study_name: str = "std1", label: Optional[str] = None) -> dict:
    """Create a study."""
    return study_tools.study_create(study_name=study_name, label=label)


@mcp_tool()
def study_create_stationary(study_name: str = "std1", step_tag: Optional[str] = None, physics_tags: Optional[Sequence[str]] = None) -> dict:
    """Create a stationary study step."""
    return study_tools.study_create_stationary(study_name=study_name, step_tag=step_tag, physics_tags=physics_tags)


@mcp_tool()
def study_create_time_dependent(
    time_range: str,
    study_name: str = "std1",
    step_tag: Optional[str] = None,
    physics_tags: Optional[Sequence[str]] = None,
) -> dict:
    """Create a time dependent study step."""
    return study_tools.study_create_time_dependent(time_range=time_range, study_name=study_name, step_tag=step_tag, physics_tags=physics_tags)


@mcp_tool()
def study_create_frequency_domain(
    frequencies: str,
    study_name: str = "std1",
    step_tag: Optional[str] = None,
    physics_tags: Optional[Sequence[str]] = None,
) -> dict:
    """Create a frequency domain study step."""
    return study_tools.study_create_frequency_domain(frequencies=frequencies, study_name=study_name, step_tag=step_tag, physics_tags=physics_tags)


@mcp_tool()
def study_solve(study_name: Optional[str] = None) -> dict:
    """Solve a study synchronously."""
    return study_tools.study_solve(study_name=study_name)


@mcp_tool()
def solver_configure_stationary(
    study_name: str = "std1",
    mode: str = "segregated",
    relative_tolerance: str = "1e-3",
    max_iterations: int = 50,
    damping: bool = True,
) -> dict:
    """Configure a stationary solver sequence best-effort."""
    return study_tools.solver_configure_stationary(
        study_name=study_name,
        mode=mode,
        relative_tolerance=relative_tolerance,
        max_iterations=max_iterations,
        damping=damping,
    )


@mcp_tool()
def solutions_list() -> dict:
    """List solutions."""
    return study_tools.solutions_list()


@mcp_tool()
def datasets_list() -> dict:
    """List datasets."""
    return study_tools.datasets_list()


@mcp_tool()
def results_evaluate(expression: Union[str, Sequence[str]], unit: Optional[str] = None, dataset: Optional[str] = None) -> dict:
    """Evaluate an expression on the current mph model."""
    return mph_backend.results_evaluate(expression=expression, unit=unit, dataset=dataset)


@mcp_tool()
def results_global_evaluate(expression: str, unit: Optional[str] = None, dataset: Optional[str] = None) -> dict:
    """Evaluate a scalar/global expression."""
    return mph_backend.results_global_evaluate(expression=expression, unit=unit, dataset=dataset)


@mcp_tool()
def results_plots_list() -> dict:
    """List plot groups in the current mph model."""
    return mph_backend.results_plots_list()


@mcp_tool()
def results_export_image(node_name: Optional[str] = None, file_path: Optional[str] = None) -> dict:
    """Export a plot image from the current mph model."""
    return mph_backend.results_export_image(node_name=node_name, file_path=file_path)


@mcp_tool()
def results_list_valid_expressions(physics_type: str = "general") -> dict:
    """Return curated valid expressions and evaluation hints for a physics type."""
    return results_tools.results_list_valid_expressions(physics_type=physics_type)


@mcp_tool()
def results_probe_expression(expression: str, unit: Optional[str] = None, dataset: Optional[str] = None) -> dict:
    """Probe whether an expression can be evaluated globally and suggest fixes."""
    return results_tools.results_probe_expression(expression=expression, unit=unit, dataset=dataset)


@mcp_tool()
def results_create_max_operator(
    operator_name: str = "maxop1",
    entity_dimension: int = 3,
    selection: Optional[Sequence[int]] = None,
    named_selection: Optional[str] = None,
    component_name: str = "comp1",
) -> dict:
    """Create a maximum coupling operator."""
    return results_tools.results_create_max_operator(
        operator_name=operator_name,
        entity_dimension=entity_dimension,
        selection=selection,
        named_selection=named_selection,
        component_name=component_name,
    )


@mcp_tool()
def results_create_average_operator(
    operator_name: str = "aveop1",
    entity_dimension: int = 3,
    selection: Optional[Sequence[int]] = None,
    named_selection: Optional[str] = None,
    component_name: str = "comp1",
) -> dict:
    """Create an average coupling operator."""
    return results_tools.results_create_average_operator(
        operator_name=operator_name,
        entity_dimension=entity_dimension,
        selection=selection,
        named_selection=named_selection,
        component_name=component_name,
    )


@mcp_tool()
def results_evaluate_on_selection(expression: str, operator_name: str, unit: Optional[str] = None, dataset: Optional[str] = None) -> dict:
    """Evaluate an expression through an existing max/average coupling operator."""
    return results_tools.results_evaluate_on_selection(expression=expression, operator_name=operator_name, unit=unit, dataset=dataset)


@mcp_tool()
def plot_list() -> dict:
    """List plot groups and export nodes in the current mph model."""
    return plot_tools.plot_list()


@mcp_tool()
def plot_export_image(plot_group: Optional[str] = None, file_path: Optional[str] = None, width: int = 1200, height: int = 900) -> dict:
    """Export a plot group to a PNG image through mph."""
    return plot_tools.plot_export_image(plot_group=plot_group, file_path=file_path, width=width, height=height)


@mcp_tool()
def plot_export_geometry_view(
    file_path: Optional[str] = None,
    plot_group: str = "pg_geom_view",
    component_name: str = "comp1",
    geometry_name: str = "geom1",
    width: int = 1200,
    height: int = 900,
) -> dict:
    """Export a geometry view PNG through mph."""
    return plot_tools.plot_export_geometry_view(
        file_path=file_path,
        plot_group=plot_group,
        component_name=component_name,
        geometry_name=geometry_name,
        width=width,
        height=height,
    )


@mcp_tool()
def gui_status() -> dict:
    """Return COMSOL Desktop GUI status."""
    return gui_backend.status()


@mcp_tool()
def gui_diagnose() -> dict:
    """Return GUI dependency, process, window, launcher, and recent log diagnostics."""
    return gui_backend.diagnose()


@mcp_tool()
def gui_open_model(file_path: str, wait_for_window: bool = True, timeout_sec: Optional[float] = None) -> dict:
    """Start COMSOL Desktop with a model file and wait for a visible window when possible."""
    return gui_backend.open_model(file_path=file_path, wait_for_window=wait_for_window, timeout_sec=timeout_sec)


@mcp_tool()
def gui_ensure_java_shell() -> dict:
    """Find and focus COMSOL Java Shell."""
    return gui_backend.ensure_java_shell()


@mcp_tool()
def gui_execute_java_shell(code: str, allow_non_model_code: bool = False, timeout_sec: float = 30) -> dict:
    """Execute Java API code in COMSOL Java Shell."""
    return gui_backend.execute_java_shell(code=code, allow_non_model_code=allow_non_model_code, timeout_sec=timeout_sec)


@mcp_tool()
def gui_capture_window() -> dict:
    """Capture the visible COMSOL main window."""
    return gui_backend.capture_window()


@mcp_tool()
def gui_capture_graphics_panel() -> dict:
    """Capture the visible COMSOL graphics panel."""
    return gui_backend.capture_graphics_panel()


@mcp_tool()
def sync_mph_model_to_gui(file_path: Optional[str] = None) -> dict:
    """Save current mph model and return the path for opening in COMSOL Desktop."""
    saved = mph_backend.model_save(file_path=file_path)
    if not saved.get("success") and file_path is None:
        saved = mph_backend.model_save_version(description="sync to gui")
        path = saved.get("latest_path")
    else:
        path = saved.get("saved_to")
    return {
        "success": bool(saved.get("success")),
        "file_path": path,
        "manual_action": f"Open this .mph file in COMSOL Desktop: {path}" if path else None,
        "save_result": saved,
    }


@mcp_tool()
def sync_gui_model_to_mph(file_path: str) -> dict:
    """Load a GUI-saved .mph file into the mph backend."""
    path = Path(file_path)
    if not path.exists():
        return {
            "success": False,
            "error": f"File not found: {file_path}",
            "manual_action": "Save the current GUI model to this path first, then retry.",
        }
    return mph_backend.model_load(str(path))


@mcp_tool()
def workflow_list_templates() -> dict:
    """List built-in COMSOL modeling workflow templates."""
    return workflow_manager.workflow_list_templates()


@mcp_tool()
def workflow_start(template_name: str, goal: str) -> dict:
    """Start a guided COMSOL modeling workflow."""
    return workflow_manager.workflow_start(template_name=template_name, goal=goal)


@mcp_tool()
def workflow_next_step(question: Optional[str] = None) -> dict:
    """Return next workflow step and recommended tools, optionally enriched by a user question."""
    return workflow_manager.workflow_next_step(question=question)


@mcp_tool()
def workflow_validate_current_step() -> dict:
    """Validate the current workflow step against the mph model state."""
    return workflow_manager.workflow_validate_current_step()


@mcp_tool()
def workflow_diagnose_model() -> dict:
    """Diagnose current model workflow completeness."""
    return workflow_manager.workflow_diagnose_model()


@mcp_tool()
def model_validate_all(physics_type: Optional[str] = None, include_results: bool = False) -> dict:
    """Run rule-based model completeness and physical setup validation."""
    return model_validator.model_validate_all(physics_type=physics_type, include_results=include_results)


@mcp_tool()
def physics_validate_setup(physics_type: Optional[str] = None) -> dict:
    """Validate physics interface presence and compatibility."""
    return model_validator.physics_validate_setup(physics_type=physics_type)


@mcp_tool()
def boundary_validate_conditions(physics_type: Optional[str] = None) -> dict:
    """Validate boundary condition coverage and common physical omissions."""
    return model_validator.boundary_validate_conditions(physics_type=physics_type)


@mcp_tool()
def material_validate_properties(physics_type: Optional[str] = None) -> dict:
    """Validate material presence and expected property coverage."""
    return model_validator.material_validate_properties(physics_type=physics_type)


@mcp_tool()
def mesh_validate(physics_type: Optional[str] = None) -> dict:
    """Validate mesh presence and provide mesh-quality recommendations."""
    return model_validator.mesh_validate(physics_type=physics_type)


@mcp_tool()
def study_validate(physics_type: Optional[str] = None) -> dict:
    """Validate study and solution presence."""
    return model_validator.study_validate(physics_type=physics_type)


@mcp_tool()
def template_list_models() -> dict:
    """List canonical model auto-build templates."""
    return template_tools.template_list_models()


@mcp_tool()
def template_build_model(template_name: str, model_name: Optional[str] = None, save_version: bool = True) -> dict:
    """Build a conservative canonical starter model through mph."""
    return template_tools.template_build_model(template_name=template_name, model_name=model_name, save_version=save_version)


@mcp_tool()
def results_validate_physics(physics_type: Optional[str] = None, evaluate: bool = False) -> dict:
    """Validate result expressions for a physics family."""
    return model_validator.results_validate_physics(physics_type=physics_type, evaluate=evaluate)


@mcp_tool()
def rag_status() -> dict:
    """Return RAG dependency, PDF, and vector store status."""
    return retriever.rag_status()


@mcp_tool()
def rag_build(rebuild: bool = False, limit: Optional[int] = None, from_package: Optional[str] = None) -> dict:
    """Build or rebuild the local vector index from PDFs or a pre-cleaned JSONL package."""
    return retriever.rag_build(rebuild=rebuild, limit=limit, from_package=from_package)


@mcp_tool()
def rag_search(query: str, n_results: int = 5, module: Optional[str] = None) -> dict:
    """Search indexed COMSOL PDF documentation."""
    return retriever.rag_search(query=query, n_results=n_results, module=module)


@mcp_tool()
def rag_list_modules() -> dict:
    """List PDF documentation modules available locally."""
    return retriever.rag_list_modules()


@mcp_tool()
def modeling_analyze_question(question: str) -> dict:
    """Classify a natural language COMSOL modeling question."""
    return modeling_assistant.analyze_question(question)


@mcp_tool()
def modeling_rag_context(question: str, n_results: int = 5) -> dict:
    """Run automatic module selection, RAG search, and structured extraction."""
    return modeling_assistant.rag_context(question=question, n_results=n_results)


@mcp_tool()
def modeling_assist(question: str, start_workflow: bool = False) -> dict:
    """Return workflow, RAG, and tool recommendations for a COMSOL modeling question."""
    return modeling_assistant.assist(question=question, start_workflow=start_workflow)


@mcp_tool()
def modeling_recommend_tools(question: str) -> dict:
    """Recommend MCP tools and draft arguments for a modeling question."""
    return modeling_assistant.recommend_tools(question)


@mcp_tool()
def docs_get(topic: str) -> dict:
    """Get embedded documentation for a topic."""
    return embedded.docs_get(topic)


@mcp_tool()
def physics_get_guide(physics_type: str) -> dict:
    """Get embedded quick guide for a physics type."""
    return embedded.physics_get_guide(physics_type)


@mcp_tool()
def modeling_best_practices(category: str) -> dict:
    """Get embedded modeling best practices."""
    return embedded.modeling_best_practices(category)


@mcp_tool()
def troubleshoot(error_type: str, context: Optional[str] = None) -> dict:
    """Get embedded troubleshooting suggestions."""
    return embedded.troubleshoot(error_type=error_type, context=context)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
