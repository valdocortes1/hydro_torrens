# -*- coding: utf-8 -*-
"""
-------------------------------------------------------------------------------
 Paquete del Núcleo Hidrológico: hydro_torrens.core
 Expone DEMProcessor, HydrologySymbology y SAGAHydrologyWrapper.
-------------------------------------------------------------------------------
"""

try:
    from .dem_processing import DEMProcessor
    from .symbology import HydrologySymbology
    from .saga_wrapper import SAGAHydrologyWrapper
    from .station_catalog import StationCatalog
    from .spatial_selection import StationSpatialSelector
    from .series_gateway import IdeamSeriesGateway
    from .quality_control import HydroQualityController
    from .frequency_analysis import (
        fit_ams_max_distributions,
        idf_from_quantiles_campos_bell,
        idf_invias_basin_weighted,
    )
    from .areal_rainfall import (
        build_areal_daily_series,
        compute_areal_reduction_factor,
        interpolate_isohyets,
    )
    from .hydrology_report import HydrologyReportBuilder
    from .morphometrics_report import MorphometricsReportBuilder
    from .pour_point_snapper import PourPointSnapper
    from .channel_graph import (
        CHANNEL_SMOOTH_LEVELS,
        ChannelGraph,
        smooth_channel_network_shapefile,
        smooth_polyline_chaikin_anchored,
    )
    from .hybrid_land_cover import HybridLandCoverFetcher, compute_weighted_cn
    from .land_cover_report import LandCoverReportBuilder
    from .runoff_coefficient import RunoffCoefficientEngine
    from .rational_method import RationalMethodEngine
    from .rational_report import RationalReportBuilder

    __all__ = [
        'DEMProcessor',
        'HydrologySymbology',
        'SAGAHydrologyWrapper',
        'StationCatalog',
        'StationSpatialSelector',
        'IdeamSeriesGateway',
        'HydroQualityController',
        'fit_ams_max_distributions',
        'idf_from_quantiles_campos_bell',
        'idf_invias_basin_weighted',
        'build_areal_daily_series',
        'compute_areal_reduction_factor',
        'interpolate_isohyets',
        'HydrologyReportBuilder',
        'MorphometricsReportBuilder',
        'PourPointSnapper',
        'CHANNEL_SMOOTH_LEVELS',
        'ChannelGraph',
        'smooth_channel_network_shapefile',
        'smooth_polyline_chaikin_anchored',
        'HybridLandCoverFetcher',
        'LandCoverReportBuilder',
        'compute_weighted_cn',
        'RunoffCoefficientEngine',
        'RationalMethodEngine',
        'RationalReportBuilder',
    ]
except Exception as e:
    import logging
    logging.error(f"[HydroTorrens Core Error] Fallo al cargar submódulos: {str(e)}")