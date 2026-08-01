set(QUANT_DEPENDENCY_MODE "vcpkg" CACHE STRING "Native dependency provider")
set_property(CACHE QUANT_DEPENDENCY_MODE PROPERTY STRINGS vcpkg pyarrow-wheel)

find_package(Python 3.12 EXACT COMPONENTS Interpreter Development.Module REQUIRED)

if(QUANT_DEPENDENCY_MODE STREQUAL "pyarrow-wheel")
    execute_process(
        COMMAND "${Python_EXECUTABLE}" -c
            "import pathlib,pyarrow; p=pathlib.Path(pyarrow.__file__).parent; support=next((p.parent/'pyarrow.libs').glob('msvcp140-*.dll')); print('|'.join(map(str,[pathlib.Path(pyarrow.get_include()),p/'arrow.lib',p/'arrow.dll',p/'parquet.lib',p/'parquet.dll',support])))"
        RESULT_VARIABLE QUANT_PYARROW_RESULT
        OUTPUT_VARIABLE QUANT_PYARROW_INFO
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )
    if(NOT QUANT_PYARROW_RESULT EQUAL 0)
        message(FATAL_ERROR "Python 3.12 environment does not provide PyArrow build metadata")
    endif()
    string(REPLACE "|" ";" QUANT_PYARROW_PATHS "${QUANT_PYARROW_INFO}")
    list(GET QUANT_PYARROW_PATHS 0 QUANT_PYARROW_INCLUDE)
    list(GET QUANT_PYARROW_PATHS 1 QUANT_ARROW_IMPLIB)
    list(GET QUANT_PYARROW_PATHS 2 QUANT_ARROW_DLL)
    list(GET QUANT_PYARROW_PATHS 3 QUANT_PARQUET_IMPLIB)
    list(GET QUANT_PYARROW_PATHS 4 QUANT_PARQUET_DLL)
    list(GET QUANT_PYARROW_PATHS 5 QUANT_PYARROW_MSVC_DLL)
    foreach(QUANT_PATH_VARIABLE IN ITEMS
        QUANT_PYARROW_INCLUDE QUANT_ARROW_IMPLIB QUANT_ARROW_DLL
        QUANT_PARQUET_IMPLIB QUANT_PARQUET_DLL QUANT_PYARROW_MSVC_DLL
    )
        file(TO_CMAKE_PATH "${${QUANT_PATH_VARIABLE}}" ${QUANT_PATH_VARIABLE})
    endforeach()
    foreach(QUANT_REQUIRED_PATH IN ITEMS
        "${QUANT_PYARROW_INCLUDE}" "${QUANT_ARROW_IMPLIB}" "${QUANT_ARROW_DLL}"
        "${QUANT_PARQUET_IMPLIB}" "${QUANT_PARQUET_DLL}" "${QUANT_PYARROW_MSVC_DLL}"
    )
        if(NOT EXISTS "${QUANT_REQUIRED_PATH}")
            message(FATAL_ERROR "Required PyArrow wheel artifact is missing: ${QUANT_REQUIRED_PATH}")
        endif()
    endforeach()

    add_library(Arrow::arrow_shared SHARED IMPORTED GLOBAL)
    set_target_properties(Arrow::arrow_shared PROPERTIES
        IMPORTED_IMPLIB "${QUANT_ARROW_IMPLIB}"
        IMPORTED_LOCATION "${QUANT_ARROW_DLL}"
        INTERFACE_INCLUDE_DIRECTORIES "${QUANT_PYARROW_INCLUDE}"
    )
    add_library(Parquet::parquet_shared SHARED IMPORTED GLOBAL)
    set_target_properties(Parquet::parquet_shared PROPERTIES
        IMPORTED_IMPLIB "${QUANT_PARQUET_IMPLIB}"
        IMPORTED_LOCATION "${QUANT_PARQUET_DLL}"
        INTERFACE_INCLUDE_DIRECTORIES "${QUANT_PYARROW_INCLUDE}"
        INTERFACE_LINK_LIBRARIES Arrow::arrow_shared
    )
    add_library(quant_nlohmann_json INTERFACE)
    target_include_directories(quant_nlohmann_json INTERFACE "${PROJECT_SOURCE_DIR}/third_party")
    add_library(nlohmann_json::nlohmann_json ALIAS quant_nlohmann_json)
    set(QUANT_HASH_LIBRARY bcrypt)

    execute_process(
        COMMAND "${Python_EXECUTABLE}" -m pybind11 --cmakedir
        RESULT_VARIABLE QUANT_PYBIND_RESULT
        OUTPUT_VARIABLE pybind11_DIR
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )
    if(NOT QUANT_PYBIND_RESULT EQUAL 0)
        message(FATAL_ERROR "pybind11 is not installed in the Python 3.12 environment")
    endif()
else()
    find_package(Arrow CONFIG REQUIRED)
    find_package(nlohmann_json CONFIG REQUIRED)
    find_package(OpenSSL REQUIRED)
    find_package(Parquet CONFIG REQUIRED)
    set(QUANT_HASH_LIBRARY OpenSSL::Crypto)
endif()

find_package(pybind11 CONFIG REQUIRED)

add_library(quant_core STATIC
    src/application.cpp
    src/artifacts.cpp
    src/data_portal.cpp
    src/engine.cpp
    src/version.cpp
)

add_library(quant::core ALIAS quant_core)

target_include_directories(quant_core
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
)

target_compile_features(quant_core PUBLIC cxx_std_20)
set_target_properties(quant_core PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_link_libraries(quant_core
    PRIVATE
        Arrow::arrow_shared
        Parquet::parquet_shared
        nlohmann_json::nlohmann_json
        ${QUANT_HASH_LIBRARY}
)

if(MSVC)
    target_compile_options(quant_core PRIVATE /W4 /permissive- /EHsc)
else()
    target_compile_options(quant_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(quant_core_cli apps/cli/main.cpp)
target_link_libraries(quant_core_cli PRIVATE quant::core nlohmann_json::nlohmann_json)
if(QUANT_DEPENDENCY_MODE STREQUAL "pyarrow-wheel")
    add_custom_command(TARGET quant_core_cli POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
            "${QUANT_ARROW_DLL}" "${QUANT_PARQUET_DLL}" "${QUANT_PYARROW_MSVC_DLL}"
            "$<TARGET_FILE_DIR:quant_core_cli>"
    )
endif()
install(TARGETS quant_core_cli RUNTIME DESTINATION bin)

pybind11_add_module(_quant_core MODULE bindings/module.cpp)
target_link_libraries(_quant_core PRIVATE quant::core)
if(QUANT_DEPENDENCY_MODE STREQUAL "pyarrow-wheel")
    add_custom_command(TARGET _quant_core POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E copy_if_different
            "${QUANT_ARROW_DLL}" "${QUANT_PARQUET_DLL}" "${QUANT_PYARROW_MSVC_DLL}"
            "$<TARGET_FILE_DIR:_quant_core>"
    )
endif()
install(TARGETS _quant_core
    LIBRARY DESTINATION "${PROJECT_SOURCE_DIR}/python/src/quant"
    RUNTIME DESTINATION "${PROJECT_SOURCE_DIR}/python/src/quant"
)
if(QUANT_DEPENDENCY_MODE STREQUAL "pyarrow-wheel")
    install(FILES
        "${QUANT_ARROW_DLL}" "${QUANT_PARQUET_DLL}" "${QUANT_PYARROW_MSVC_DLL}"
        DESTINATION bin
    )
    install(FILES
        "${QUANT_ARROW_DLL}" "${QUANT_PARQUET_DLL}" "${QUANT_PYARROW_MSVC_DLL}"
        DESTINATION "${PROJECT_SOURCE_DIR}/python/src/quant"
    )
endif()

if(BUILD_TESTING)
    add_executable(
        quant_core_tests
        tests/test_main.cpp
        tests/engine_test.cpp
        tests/version_test.cpp
    )
    target_link_libraries(quant_core_tests PRIVATE quant::core)
    add_test(NAME quant_core_tests COMMAND quant_core_tests)
endif()
