cmake_minimum_required(VERSION 3.28)

project(
    quant_system
    VERSION 0.1.0
    DESCRIPTION "A-share daily quantitative research and simulation platform"
    LANGUAGES CXX
)

include(CTest)

add_subdirectory(cpp)
