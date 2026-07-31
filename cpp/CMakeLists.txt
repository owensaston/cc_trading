add_library(quant_core STATIC
    src/version.cpp
)

add_library(quant::core ALIAS quant_core)

target_include_directories(quant_core
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
)

target_compile_features(quant_core PUBLIC cxx_std_20)

if(MSVC)
    target_compile_options(quant_core PRIVATE /W4 /permissive- /EHsc)
else()
    target_compile_options(quant_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(quant_core_cli apps/cli/main.cpp)
target_link_libraries(quant_core_cli PRIVATE quant::core)

if(BUILD_TESTING)
    add_executable(quant_core_tests tests/version_test.cpp)
    target_link_libraries(quant_core_tests PRIVATE quant::core)
    add_test(NAME quant_core.version COMMAND quant_core_tests)
endif()
