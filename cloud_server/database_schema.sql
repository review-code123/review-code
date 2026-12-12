



CREATE TABLE IF NOT EXISTS machines (
    machine_id VARCHAR(50) PRIMARY KEY COMMENT '农机ID',
    machine_type VARCHAR(50) NOT NULL COMMENT '农机类型',
    machine_name VARCHAR(100) COMMENT '农机名称',
    machine_model VARCHAR(100) COMMENT '农机型号（ID）',
    oil_capacity FLOAT DEFAULT 100.0 COMMENT '油箱容量(升)',
    work_speed FLOAT COMMENT '作业速度(亩/小时)',
    work_fuel FLOAT COMMENT '作业油耗(升/小时)',
    road_speed FLOAT COMMENT '道路速度(公里/小时)',
    road_fuel FLOAT COMMENT '道路油耗(升/小时)',
    safe_oil_threshold FLOAT DEFAULT 20.0 COMMENT '安全油量阈值(升)',
    line_count INT COMMENT '行数（旋耕、播种、移栽类农机）',
    line_spacing FLOAT COMMENT '行距(厘米)（旋耕、播种、移栽类农机）',
    furrow_width FLOAT COMMENT '垄宽(厘米)（旋耕类农机）',
    plant_spacing FLOAT COMMENT '株距(厘米)（播种、移栽类农机）',
    sowing_depth FLOAT COMMENT '播种深度(厘米)（播种、移栽类农机）',
    work_capacity FLOAT COMMENT '容量(升或吨)（收获机、运输车）',
    pesticide_application_rate FLOAT COMMENT '农药喷施率(升/亩)（植保机、无人机）',
    flight_altitude FLOAT COMMENT '飞行高度(米)（无人机）',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    INDEX idx_machine_type (machine_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='农机基本信息表';


CREATE TABLE IF NOT EXISTS machine_status (
    machine_id VARCHAR(50) PRIMARY KEY COMMENT '农机ID（主键，确保每台农机只有一条记录）',
    status VARCHAR(20) NOT NULL COMMENT '状态：空闲/作业中/加油中/移动中/暂停/故障/离线',
    position_x DOUBLE COMMENT 'X坐标（GPS经度或像素坐标，使用DOUBLE保证6位小数精度）',
    position_y DOUBLE COMMENT 'Y坐标（GPS纬度或像素坐标，使用DOUBLE保证6位小数精度）',
    fuel_level FLOAT COMMENT '当前油量(升)',
    current_task_id VARCHAR(50) COMMENT '当前任务ID（支持字符串格式，如task_1, task_2等）',
    current_plot_id INT COMMENT '当前地块ID',
    task_type VARCHAR(200) COMMENT '任务类型：tillage/fertilization/sowing（支持JSON格式存储列表）',
    progress FLOAT DEFAULT 0.0 COMMENT '任务执行进度（0-100）',
    current_path_point INT DEFAULT 0 COMMENT '当前路径点索引',
    total_path_points INT DEFAULT 0 COMMENT '总路径点数量',
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    INDEX idx_status (status),
    INDEX idx_update_time (update_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='农机实时状态表';


CREATE TABLE IF NOT EXISTS commands (
    command_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    machine_id VARCHAR(50) NOT NULL COMMENT '目标农机ID',
    command_type VARCHAR(50) NOT NULL COMMENT '指令类型：goto_plot/return_refuel/pause/resume/shutdown',
    command_data JSON COMMENT '指令数据(JSON格式)',
    status VARCHAR(20) DEFAULT 'pending' COMMENT '状态：pending/sent/acknowledged/completed/failed',
    priority INT DEFAULT 0 COMMENT '优先级(数字越大优先级越高)',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    sent_at TIMESTAMP NULL COMMENT '发送时间',
    ack_at TIMESTAMP NULL COMMENT '确认时间',
    completed_at TIMESTAMP NULL COMMENT '完成时间',
    error_message TEXT COMMENT '错误信息',
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    INDEX idx_machine_status (machine_id, status),
    INDEX idx_created_at (created_at),
    INDEX idx_priority (priority DESC),
    UNIQUE KEY uk_machine_pending (machine_id, status) COMMENT '确保每台农机的每个状态只有一条记录'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='指令表';


CREATE TABLE IF NOT EXISTS work_history (
    history_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    machine_id VARCHAR(50) NOT NULL COMMENT '农机ID',
    plot_id INT NOT NULL COMMENT '地块ID',
    task_type VARCHAR(50) NOT NULL COMMENT '任务类型',
    start_time TIMESTAMP NOT NULL COMMENT '开始时间',
    end_time TIMESTAMP NULL COMMENT '结束时间',
    start_position_x DOUBLE COMMENT '起始X坐标（GPS经度或像素坐标，使用DOUBLE保证6位小数精度）',
    start_position_y DOUBLE COMMENT '起始Y坐标（GPS纬度或像素坐标，使用DOUBLE保证6位小数精度）',
    end_position_x DOUBLE COMMENT '结束X坐标（GPS经度或像素坐标，使用DOUBLE保证6位小数精度）',
    end_position_y DOUBLE COMMENT '结束Y坐标（GPS纬度或像素坐标，使用DOUBLE保证6位小数精度）',
    start_fuel FLOAT COMMENT '起始油量',
    end_fuel FLOAT COMMENT '结束油量',
    fuel_consumed FLOAT COMMENT '消耗油量',
    area_worked FLOAT COMMENT '作业面积(亩)',
    work_duration FLOAT COMMENT '作业时长(小时)',
    status VARCHAR(20) DEFAULT 'completed' COMMENT '状态：completed/interrupted/failed',
    notes TEXT COMMENT '备注',
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    INDEX idx_machine_time (machine_id, start_time),
    INDEX idx_plot_id (plot_id),
    INDEX idx_task_type (task_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='作业历史记录表';


CREATE TABLE IF NOT EXISTS error_logs (
    log_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    machine_id VARCHAR(50) COMMENT '农机ID',
    error_type VARCHAR(50) NOT NULL COMMENT '错误类型',
    error_message TEXT NOT NULL COMMENT '错误信息',
    error_data JSON COMMENT '错误详细数据',
    severity VARCHAR(20) DEFAULT 'warning' COMMENT '严重程度：info/warning/error/critical',
    occurred_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '发生时间',
    resolved_at TIMESTAMP NULL COMMENT '解决时间',
    resolved_by VARCHAR(100) COMMENT '解决人',
    resolution_notes TEXT COMMENT '解决说明',
    INDEX idx_machine_time (machine_id, occurred_at),
    INDEX idx_severity (severity),
    INDEX idx_resolved (resolved_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='错误日志表';


CREATE TABLE IF NOT EXISTS connection_logs (
    log_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    machine_id VARCHAR(50) COMMENT '农机ID',
    event_type VARCHAR(20) NOT NULL COMMENT '事件类型：connect/disconnect/heartbeat_timeout',
    ip_address VARCHAR(50) COMMENT 'IP地址',
    occurred_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '发生时间',
    INDEX idx_machine_time (machine_id, occurred_at),
    INDEX idx_event_type (event_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='连接日志表';


CREATE TABLE IF NOT EXISTS system_events (
    event_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    event_type VARCHAR(50) NOT NULL COMMENT '事件类型：machine_idle/machine_fuel_low/machine_task_complete/machine_refuel_complete/machine_error',
    machine_id VARCHAR(50) NOT NULL COMMENT '农机ID',
    event_data JSON COMMENT '事件详细数据',
    status VARCHAR(20) DEFAULT 'pending' COMMENT '处理状态：pending/processing/processed/failed',
    priority INT DEFAULT 0 COMMENT '优先级(数字越大优先级越高)',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    processed_at TIMESTAMP NULL COMMENT '处理时间',
    processor VARCHAR(100) COMMENT '处理者',
    notes TEXT COMMENT '处理备注',
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    INDEX idx_status_priority (status, priority DESC),
    INDEX idx_machine_time (machine_id, created_at),
    INDEX idx_event_type (event_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统事件表';






CREATE TABLE IF NOT EXISTS machine_capacity_config (
    machine_key VARCHAR(50) PRIMARY KEY COMMENT '机具键名，如 cf_machine',
    capacity INT NOT NULL DEFAULT 0 COMMENT '数量（台）',
    name VARCHAR(100) COMMENT '机具名称',
    machine_id_label VARCHAR(100) COMMENT '机具型号/ID',
    work_type VARCHAR(100) COMMENT '作业类型',
    special_equipment VARCHAR(200) COMMENT '专用装备',
    work_speed FLOAT COMMENT '作业速度（亩/小时）',
    work_area_min FLOAT COMMENT '作业面积最小值（亩）',
    work_area_max FLOAT COMMENT '作业面积最大值（亩）',
    work_fuel FLOAT COMMENT '作业油耗（升/小时）',
    road_fuel FLOAT COMMENT '道路行驶油耗（升/小时）',
    road_speed FLOAT COMMENT '道路行驶速度（公里/小时）',
    refuel_time FLOAT COMMENT '加油时间（小时）',
    safe_oil_threshold FLOAT DEFAULT 20.0 COMMENT '安全油量阈值（升）',
    oil_capacity FLOAT DEFAULT 100.0 COMMENT '油箱容量（升）',
    line_count INT COMMENT '行数',
    line_spacing FLOAT COMMENT '行距（厘米）',
    furrow_width FLOAT COMMENT '垄宽（厘米）',
    plant_spacing FLOAT COMMENT '株距（厘米）',
    sowing_depth FLOAT COMMENT '播种深度（厘米）',
    work_capacity FLOAT COMMENT '容量（收获机/运输车）',
    pesticide_application_rate FLOAT COMMENT '农药喷施率（升/亩）',
    flight_altitude FLOAT COMMENT '飞行高度（米，无人机）',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='农机具配置表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS warehouse_inventory (
    item_key VARCHAR(100) PRIMARY KEY COMMENT '物料唯一键，格式：类型:名称，如 fertilizer:氮肥',
    item_category VARCHAR(50) NOT NULL COMMENT '分类：fertilizer/pesticide/seed',
    item_name VARCHAR(100) NOT NULL COMMENT '物料名称',
    quantity FLOAT NOT NULL DEFAULT 0.0 COMMENT '库存数量',
    unit VARCHAR(20) COMMENT '单位：公斤/瓶/克',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='仓库库存表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS material_consumption_rates (
    rate_key VARCHAR(100) PRIMARY KEY COMMENT '消耗标准唯一键，格式：类型:名称[:地块id]',
    rate_category VARCHAR(50) NOT NULL COMMENT '分类：fertilizer_rate/pesticide_rate/seed_rate/plot_fertilizer_rate/disease_pesticide',
    item_name VARCHAR(100) NOT NULL COMMENT '物料名称或疾病名称',
    plot_id INT DEFAULT NULL COMMENT '地块编号（NULL表示全局标准）',
    rate_value FLOAT DEFAULT NULL COMMENT '消耗标准数值',
    mapped_value VARCHAR(100) DEFAULT NULL COMMENT '映射值（如疾病对应农药名）',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='物料消耗标准表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS plot_config (
    plot_id INT PRIMARY KEY COMMENT '地块编号（1起始）',
    area FLOAT NOT NULL COMMENT '地块面积（亩）',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='地块配置表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS plot_environment_options (
    plot_id INT NOT NULL COMMENT '地块编号',
    param_key VARCHAR(100) NOT NULL COMMENT '参数键名，如 soil_ph/temperature/has_disease',
    param_value JSON NOT NULL COMMENT '参数值（JSON数组或JSON值）',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (plot_id, param_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='地块环境参数配置表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS plot_operation_status (
    plot_id INT NOT NULL COMMENT '地块编号',
    operation_type VARCHAR(50) NOT NULL COMMENT '作业类型：seeding/bedding/harvest',
    status INT NOT NULL DEFAULT 0 COMMENT '状态：0=未完成，1=已完成',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (plot_id, operation_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='地块作业状态表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS harvest_threshold_days (
    crop_type VARCHAR(100) PRIMARY KEY COMMENT '作物类型，"默认"为通用阈值',
    threshold_days INT NOT NULL COMMENT '定植到采收的阈值天数',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采收阈值配置表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS environment_thresholds (
    param_key   VARCHAR(50) PRIMARY KEY COMMENT '阈值参数键名，如 ph/soil_temp',
    min_value   DOUBLE NOT NULL COMMENT '阈值下限',
    max_value   DOUBLE NOT NULL COMMENT '阈值上限',
    sort_order  INT NOT NULL DEFAULT 0 COMMENT '排序序号，保证14个键顺序',
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='环境参数阈值配置表（来自farm_resources_config）';


CREATE TABLE IF NOT EXISTS sessions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    start_time DATETIME NOT NULL,
    end_time DATETIME NULL,
    status VARCHAR(20) DEFAULT 'running',
    INDEX idx_start_time (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='耕整播种调度会话表';


CREATE TABLE IF NOT EXISTS logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT,
    timestamp DATETIME(3) NOT NULL,
    content TEXT NOT NULL,
    INDEX idx_session_id (session_id),
    INDEX idx_timestamp (timestamp),
    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='耕整播种调度日志表';


CREATE TABLE IF NOT EXISTS sessions_G (
    id INT AUTO_INCREMENT PRIMARY KEY,
    start_time DATETIME NOT NULL,
    end_time DATETIME NULL,
    status VARCHAR(20) DEFAULT 'running',
    INDEX idx_start_time (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='田间管理调度会话表';


CREATE TABLE IF NOT EXISTS logs_G (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT,
    timestamp DATETIME(3) NOT NULL,
    content TEXT NOT NULL,
    INDEX idx_session_id (session_id),
    INDEX idx_timestamp (timestamp),
    FOREIGN KEY (session_id) REFERENCES sessions_G (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='田间管理调度日志表';


CREATE TABLE IF NOT EXISTS sessions_S (
    id INT AUTO_INCREMENT PRIMARY KEY,
    start_time DATETIME NOT NULL,
    end_time DATETIME NULL,
    status VARCHAR(20) DEFAULT 'running',
    INDEX idx_start_time (start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='作物采收调度会话表';


CREATE TABLE IF NOT EXISTS logs_S (
    id INT AUTO_INCREMENT PRIMARY KEY,
    session_id INT,
    timestamp DATETIME(3) NOT NULL,
    content TEXT NOT NULL,
    INDEX idx_session_id (session_id),
    INDEX idx_timestamp (timestamp),
    FOREIGN KEY (session_id) REFERENCES sessions_S (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='作物采收调度日志表';


CREATE TABLE IF NOT EXISTS shared_state_snapshots (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    state_id VARCHAR(100) NOT NULL COMMENT '状态标识\uff08作物周期或任务链\uff09',
    state_version INT NOT NULL COMMENT '共享状态版本\u5f53\u6b21\u8ba1\u6570\uff0c\u4ece0\u5f00\u59cb',
    parent_version INT NULL COMMENT '\u7236\u7248\u672c\u53f7',
    operation_date DATE NULL COMMENT '\u5f53\u524d\u6a21\u62df\u65e5\u671f',
    operation_stage VARCHAR(50) NULL COMMENT '\u8015\u6574\u64ad\u79cd|\u7530\u95f4\u7ba1\u7406|\u4f5c\u7269\u91c7\u6536|unknown',
    source_session_id VARCHAR(100) NULL COMMENT '\u5bf9\u5e94\u8c03\u5ea6\u4f1a\u8bdd ID',
    operator_name VARCHAR(50) NULL COMMENT '\u6700\u8fd1\u4e00\u6b21\u72b6\u6001\u66f4\u65b0\u7c7b\u578b',
    changed_fields JSON NULL COMMENT '\u672c\u6b21\u540c\u6b65\u6d89\u53ca\u7684\u5b57\u6bb5\uff08W/L/C/M/R/K/A/H\uff09',
    state_json JSON NOT NULL COMMENT '\u5b8c\u6574\u5171\u4eab\u72b6\u6001\u5feb\u7167 JSON',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '\u5feb\u7167\u751f\u6210\u65f6\u95f4',
    UNIQUE KEY uk_state_version (state_id, state_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='\u5171\u4eab\u51b3\u7b56\u72b6\u6001\u5feb\u7167\u8868\uff08\u8bba\u6587\u5bf9\u9f50\uff09';

CREATE TABLE IF NOT EXISTS shared_state_context_links (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    state_id VARCHAR(100) NOT NULL COMMENT '\u5171\u4eab\u72b6\u6001\u6807\u8bc6',
    source_session_id VARCHAR(100) NULL COMMENT '\u8c03\u5ea6\u4f1a\u8bdd ID',
    task_id VARCHAR(100) NULL COMMENT '\u4efb\u52a1 ID',
    machine_id VARCHAR(100) NULL COMMENT '\u519c\u673a ID',
    plot_id VARCHAR(100) NULL COMMENT '\u5730\u5757 ID',
    state_version INT NULL COMMENT '\u5199\u5165\u65f6\u7684\u5171\u4eab\u72b6\u6001\u7248\u672c',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP COMMENT '\u5173\u8054\u521b\u5efa\u65f6\u95f4',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '\u5173\u8054\u66f4\u65b0\u65f6\u95f4',
    KEY idx_ctx_session (source_session_id),
    KEY idx_ctx_task (task_id),
    KEY idx_ctx_machine (machine_id),
    KEY idx_ctx_plot (plot_id),
    KEY idx_ctx_state (state_id),
    KEY idx_ctx_machine_task (machine_id, task_id),
    KEY idx_ctx_session_task (source_session_id, task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='\u5171\u4eab\u72b6\u6001\u4e0a\u4e0b\u6587\u5b9a\u4f4d\u8868\uff08\u8bba\u6587\u5bf9\u9f50\uff09';
