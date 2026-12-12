# D-MADE for Agricultural Decision Support and Machinery Scheduling

[Repository layout](#layout) · [Android build](#android)

**D-MADE** stands for *Dependency-Guided Maintenance of Agricultural Decision Executability under Dynamic Conditions*.

D-MADE helps farm managers plan tillage and sowing, field management, and harvest. In the desktop application, a manager maps plots, configures machinery and supplies, and enters a planning date and objective. The system uses weather, soil and crop observations together with agronomic knowledge to decide which operations each plot needs. A rolling-horizon adaptive large neighborhood search (ALNS) then assigns machines and schedules the work.

The Android terminal receives tasks and reports position, progress, fuel level and exceptions. D-MADE tracks the records behind each decision to determine what needs another check. A drop in seed stock can require a new assignment for sowing. A change in the soil conditions supporting that decision can also prompt a fresh assessment of whether the plot is ready for sowing.

## 1. Project scope and entry points

This repository contains the D-MADE method, agent prompts, scheduler, database schema, communication services, desktop application and Android terminal. The review scope covers the proposed method. Field observations, site maps, farm databases, knowledge collections, service credentials and evaluation records remain private.

| Goal | Start with | Requirements |
| --- | --- | --- |
| Inspect decision and scheduling logic | Section 2 | Source files only |
| Configure the desktop application and farm inputs | Sections 4–7 | Python packages, MySQL, farm inputs, a model endpoint and the evidence required for the task |
| Connect a machinery terminal | Section 9 | Android build tools, a reachable desktop service and a registered machine |

## 2. Method-to-code mapping

LangGraph coordinates six agents through a Planner–ReAct workflow. Environmental monitoring, knowledge search and data matching provide evidence. Mission planning, predictive decision and mission activation use that evidence to maintain the candidate operations.

| Component | Source |
| --- | --- |
| Environmental monitoring and plot observation checks | [environment_agent.py](Agents/environment_agent.py) |
| Agronomic knowledge search and growth-stage identification | [query_agent.py](Agents/query_agent.py) |
| Data matching, missing-value estimation and provenance | [prompt_generation_agent.py](Agents/prompt_generation_agent.py) |
| Mission planning, objective decomposition and task dependencies | [farm_agent.py](Agents/farm_agent.py) |
| Predictive decisions and revisions to agronomic recommendations | [decision_agent.py](Agents/decision_agent.py) |
| Workflow coordination, candidate maintenance and mission activation | [master_agent.py](Agents/master_agent.py) |
| Agronomic validity, independent admission and joint realizability | [executability.py](shared_state/executability.py) |
| Tillage and sowing, field management, harvest | [Geng_Zhong.py](scheduling/Geng_Zhong.py) · [Guan.py](scheduling/Guan.py) · [Shou.py](scheduling/Shou.py) |
| Plot tasks, machine availability and material constraints | [scenario.py](scheduling/scenario.py) · [resource_constraints.py](scheduling/resource_constraints.py) |
| Rolling planning horizon and ALNS solver | [horizon.py](scheduling/horizon.py) · [alns.py](scheduling/alns.py) |
| Road graph and travel distance | [road_planning.py](scheduling/road_planning.py) · [route_distance.py](scheduling/route_distance.py) |
| Dispatch checks, execution feedback and replanning | [submission.py](scheduling/submission.py) · [async_replan_bridge.py](shared_state/async_replan_bridge.py) · [replanning.py](scheduling/replanning.py) |

<a id="layout"></a>

## 3. Repository layout

| Path | Contents |
| --- | --- |
| [Agents/](Agents/) | Six agents, tools, prompts and date-aware evidence retrieval |
| [farm_inputs/](farm_inputs/) | Crop and service settings, database access for plots, machinery and inventory |
| [shared_state/](shared_state/) | Decision and execution records, dependencies, access rules, versioning and persistence |
| [scheduling/](scheduling/) | Task generation, ALNS, routing, assignment checks and visualization |
| [machine_materials/](machine_materials/) | Machine types, operating capacities, materials and warehouse models |
| [cloud_server/](cloud_server/) | MySQL initialization, data access, WebSocket communication, commands and events |
| [ui/](ui/) · [run_ui.py](run_ui.py) | PyQt5 desktop application and launcher |
| [farm_machine_android/](farm_machine_android/) | Kotlin terminal, location services, task reception and field feedback |

## 4. Requirements and installation

The desktop workflow uses Python 3.11 and a MySQL 8.0-compatible server. Run the following commands in Windows PowerShell from the project root.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install PyQt5==5.15.7 numpy==1.24.3 pydantic==2.11.7 PyMySQL==1.1.2 watchdog==2.1.6
python -m pip install pypdf==6.14.2 python-docx==1.2.0 requests==2.31.0 simpy==4.1.1 typing_extensions==4.15.0 websockets==16.0
python -m pip install langchain-core==0.3.75 langchain-deepseek==0.1.4 langgraph==0.6.7 langchain-community==0.3.16
```

For local knowledge retrieval, install the embedding and vector search packages below. The first use of BGE-M3 requires cached model files or network access to download them.

```powershell
python -m pip install faiss-cpu==1.8.0 langchain-huggingface==0.3.1 sentence-transformers==5.5.1
```

## 5. Local configuration

Create a UTF-8 `.env` file at the project root with one `NAME=value` entry per line. Alternatively, open **System Setup** in the desktop application and click **Save All Configurations** to write the settings locally. At startup, the [configuration module](farm_inputs/llm_config.py) gives existing process environment variables priority.

| Service | Settings |
| --- | --- |
| MySQL | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_CHARSET` |
| Crop and location | `DEFAULT_CROP_TYPE`, `DEFAULT_CITY` |
| Model endpoint | `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY` |
| Weather forecasts | `WEATHER_FORECAST_API_URL`, `WEATHER_FORECAST_API_KEY` |
| Weather warnings | `WEATHER_WARNING_API_URL`, `WEATHER_WARNING_API_KEY`, `WEATHER_WARNING_PROVINCE_CODE`, `WEATHER_WARNING_CITY_CODE` |
| Web search and model downloads | `SEARCH_API_URL`, `SEARCH_API_KEY` and optional `HF_TOKEN` |
| Android maps and location | `AMAP_API_KEY`, configured before building the APK |

The paper uses DeepSeek-V3.2. Set `LLM_MODEL` to the provider's identifier for that deployment and check the endpoint address. Inference defaults are `LLM_TEMPERATURE=0`, `LLM_TOP_P=1` and `LLM_MAX_TOKENS=4096`. Keep credentials local and exclude private settings from commits and shared copies.

## 6. Database setup and farm inputs

1. Start MySQL and configure a dedicated database account with permission to create the database and tables and to read and write application records.
2. Run the [schema initializer](cloud_server/init_database.py) with the command below.

```powershell
python -m cloud_server.init_database
```

The initializer creates missing tables from [database_schema.sql](cloud_server/database_schema.sql) and verifies their presence. Populate the relevant tables with local records before planning an operation.

| Inputs and outputs | Tables |
| --- | --- |
| Plot areas, environmental parameters and operation completion status | `plot_config`, `plot_environment_options`, `plot_operation_status` |
| Fleet size, operating parameters, machine identifiers and status | `machine_capacity_config`, `machines`, `machine_status` |
| Stock levels and material consumption rates | `warehouse_inventory`, `material_consumption_rates` |
| Agronomic thresholds and days to harvest | `environment_thresholds`, `harvest_threshold_days` |
| Commands, work history and events | `commands`, `work_history`, `system_events` |
| Decision snapshots and links to tasks, plots and machines | `shared_state_snapshots`, `shared_state_context_links` |

Use **Agricultural Equipment Setup** to maintain the fleet and **Material Setup** to enter seed, fertilizer and pesticide stocks. **System Setup** can extract consumption rates and environmental thresholds from local documents. Review the extracted values before confirming the database write.

## 7. Plot mapping and roads

Open **Lot Demarcation** in the desktop application.

1. Choose **Load Image** to open a PNG, JPEG or BMP map. In **GPS Calibration**, enter the coordinates of the five reference points on the image.
2. Choose **Start Marking**. Left-click each vertex and right-click to close the polygon. Check the plot number and area in mu.
3. Use **Mark Warehouse** to locate the warehouse. Draw roads with **Mark Roads** and **Finish Roads**, then choose **Generate Route Graph**.
4. Check the plot list and click **Save to Config File**. The application writes plot areas to MySQL and stores the image path, boundaries, warehouse, roads and calibration in `scheduling/field_marking_config.json`.

**Check the database before saving.** The [plot synchronization code](farm_inputs/farm_resources_config.py) replaces the rows in `plot_config` in plot ID order, assigning consecutive IDs from 1. New plots without environmental settings take their initial values from plot 1. Supply valid settings for plot 1 in `plot_environment_options` before the first synchronization and verify each plot afterward.

Routing uses A* on the road network. If the graph has no connecting route, the scheduler estimates straight-line travel using the map scale when available. The warehouse is the initial departure point for a machine without a reported position. Check the calibration and both endpoints before dispatch. A visit with an unresolved endpoint or an invalid GPS path cannot be released to a terminal.

## 8. Agronomic knowledge retrieval and historical inputs

The [query agent](Agents/query_agent.py) reads TXT, Markdown, PDF, DOCX and JSONL files from `docs/knowledge/`. Place files in that directory or open **System Setup** and choose **Import File** under **Local Knowledge Base**. Prefix document names with `耕整播种`, `田间管理`, `作物采收` or `产后处理` to identify tillage and sowing, field management, harvest or postharvest material.

- For documents, record the date each file first became available in `docs/knowledge/availability.json`. The example below shows the expected format.
- For JSONL, each line needs `available_on` and `content`. The `stage` field is optional. Where both the manifest and record specify dates, the later date applies.

```json
{
  "田间管理-施肥指南.pdf": "2025-03-01"
}
```

Dated queries filter sources by their availability on the decision date. BGE-M3 encodes 512-token windows with a 64-token overlap on the CPU. FAISS retrieves ten candidates from normalized embeddings. The query agent keeps matches with squared Euclidean distance at most 0.9, gives priority to the relevant stage and returns up to five passages.

[Historical queries](Agents/replay.py) read the weather information available on that date from `docs/weather/YYYY-MM-DD.json`. Group `forecast` and `warning` by city name and retain the provider's `error_code` and `result` fields. Historical planning also requires matching plot, fleet and inventory records. Missing mandatory evidence blocks admission for the affected action.

Two additional local inputs support review of a planning run. The date in each filename is the decision date.

| Local file | Contents and use |
| --- | --- |
| `docs/dependencies/YYYY-MM-DD.json` | Group records by operation stage and then by action ID, such as `耕整播种` and `1:sowing`. Use `required_support` for typed evidence paths and `dependencies_complete` for the review status of the list. The same records can be supplied through `action_constraints` for a single stage. |
| `docs/pd_tr/YYYY-MM-DD.json` | A JSON array of plot-level results from the external PD-TR detector. Supply one record per plot with `model` set to `PD-TR`, a positive `plot_id`, a `source_id`, ISO dates `observed_on` and `available_on`, a Boolean `has_disease`, a `disease_type` or `null`, and `confidence` between 0 and 1. The [input reader](Agents/replay.py) excludes results unavailable on the decision date. |

For an action, `predecessors` maps an operation on the same plot or an action ID on another plot to the minimum interval in hours. Use `completed_lags` for a previously completed action identified by `YYYY-MM-DD|plot:task`. The fields `window_start`, `window_end` and `due` use the scheduler’s hour scale. The optional `operation_window` uses ISO calendar dates for `start` and `end`.

<a id="android"></a>

## 9. Android terminal build and connection

The [Android project](farm_machine_android/) specifies Gradle Wrapper 8.2, Android Gradle Plugin 8.2.2 and Kotlin 1.9.20. Use JDK 17 and Android SDK Platform 34. Set `ANDROID_HOME` or specify `sdk.dir` in `farm_machine_android/local.properties`. The minimum device API level is 21.

**Windows PowerShell**

```powershell
java -version
Set-Location farm_machine_android
.\gradlew.bat :app:assembleDebug
Set-Location ..
```

**Linux or macOS**

```bash
(cd farm_machine_android && sh ./gradlew :app:assembleDebug)
```

The debug APK is written to `farm_machine_android/app/build/outputs/apk/debug/app-debug.apk`. Configure `AMAP_API_KEY` before building to enable AMap mapping and location services. The [build script](farm_machine_android/app/build.gradle.kts) checks `local.properties`, the process environment and the project root `.env` in that order.

1. Start the desktop application and check the communication service switch in the status bar. The [WebSocket server](cloud_server/websocket_server.py) listens on `0.0.0.0:80` by default.
2. In the Android settings, enter the machine ID and type recorded in `machines` and the server URL. For the default port, use `ws://<desktop-LAN-address>:80`.
3. Connect over a trusted local network. Open **Machine Directory** on the desktop to confirm the device is online, then verify task reception and the return of position, fuel level and progress.

Allow location access before connecting. The terminal needs a valid position and a successful registration acknowledgment. In **Device tracking**, enter the measured fuel percentage and tap **Confirm fuel reading**. Repeat after refueling. The service converts percentages to litres using the registered tank capacity. It waits for an idle terminal and a fuel reading before releasing a field assignment. Keep the host clock in the farm’s local time zone.

The service accepts `device_tracking` reports by default. For **Route playback**, use an independent service instance with its own database and working directory. Set `D_MADE_EXECUTION_MODE=route_playback` in that service’s process environment, enable **Route playback** in Android Settings and reconnect. Playback derives positions and fuel estimates from the route. The service rejects reports from the other mode.
