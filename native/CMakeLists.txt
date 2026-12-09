cmake_minimum_required(VERSION 3.16)
project(glossary_filter LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(glossary_filter SHARED glossary_filter.cpp)
set_target_properties(glossary_filter PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_SOURCE_DIR}/.."
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_SOURCE_DIR}/.."
)

if (MSVC)
    target_compile_options(glossary_filter PRIVATE /O2 /W4)
else()
    target_compile_options(glossary_filter PRIVATE -O3 -Wall -Wextra)
    find_package(Threads REQUIRED)
    target_link_libraries(glossary_filter PRIVATE Threads::Threads)
endif()
