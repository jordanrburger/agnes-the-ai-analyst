export type paths = Record<string, never>;
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        ActivityFrame: {
            emoji?: string | null;
            id?: string | null;
            kind: "starting" | "thinking" | "compacting" | "tool_input" | "reaction";
            seq?: number | null;
            tool?: string | null;
            tool_use_id?: string | null;
            type: "activity";
        };
        AdminChangeDoneFrame: {
            category?: string | null;
            failed?: boolean;
            id?: string | null;
            request_id: string;
            seq?: number | null;
            status?: number | null;
            summary?: string | null;
            turn_id?: string | null;
            type: "admin_change_done";
        };
        AdminChangeRequestFrame: {
            digest?: string | null;
            expires_at?: string | null;
            id?: string | null;
            preview?: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            request_id: string;
            seq?: number | null;
            turn_id?: string | null;
            type: "admin_change_request";
        };
        AdminChangeResolvedFrame: {
            id?: string | null;
            request_id: string;
            result_status?: number | null;
            seq?: number | null;
            state: string;
            state_reason?: string | null;
            turn_id?: string | null;
            type: "admin_change_resolved";
        };
        AdmissionReadyFrame: {
            protocol: 1;
            type: "admission_ready";
        };
        AnswerCard: {
            change?: string | null;
            compare?: string | null;
            data_as_of?: string | null;
            filters: components["schemas"]["CardFilter"][];
            headline?: string | null;
            label: string;
            period: string;
            value: string;
        };
        AnswerSources: {
            brain?: components["schemas"]["BrainSource"][] | null;
            cant_help?: components["schemas"]["CantHelp"] | null;
            card?: components["schemas"]["AnswerCard"] | null;
            claims: components["schemas"]["SourceClaim"][];
            declared: boolean;
        };
        ApprovalDecisionFrame: {
            change?: string | null;
            decision: "allow" | "allow_session" | "deny";
            request_id: string;
            type: "approval_decision";
        };
        ApprovalDecisionRefusedFrame: {
            reason: string;
            request_id: string;
            type: "approval_decision_refused";
        };
        ApprovalRequestFrame: {
            allow_session?: boolean | null;
            always_asks?: boolean | null;
            attended?: boolean | null;
            command: string;
            command_cut?: boolean | null;
            decidable?: boolean | null;
            durable?: boolean | null;
            id?: string | null;
            owner_check?: boolean | null;
            parked?: boolean | null;
            plan?: string | null;
            preview?: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            reason: string;
            request_id: string;
            seq?: number | null;
            timeout_seconds?: number | null;
            tool: string;
            tool_use_id?: string | null;
            turn_id?: string | null;
            type: "approval_request";
        };
        ApprovalResolvedFrame: {
            decision: "allow" | "allow_session" | "deny" | "timeout" | "cancelled" | "unattended" | "superseded";
            id?: string | null;
            reason?: string | null;
            remembered?: boolean | null;
            request_id: string;
            seq?: number | null;
            tool_use_id?: string | null;
            turn_id?: string | null;
            type: "approval_resolved";
        };
        ArtifactAttachment: {
            ref: string;
        };
        AssistantMessageFrame: {
            artifacts?: components["schemas"]["ConversationArtifact"][] | null;
            cache_creation_1h_tokens?: number | null;
            cache_creation_tokens?: number | null;
            cache_read_tokens?: number | null;
            content: string;
            id?: string | null;
            interrupted_message?: string | null;
            interrupted_reason?: string | null;
            llm_calls?: number | null;
            llm_duration_ms?: number | null;
            llm_ttfb_ms?: number | null;
            model?: string | null;
            parts?: (components["schemas"]["TextPart"] | components["schemas"]["ToolPart"])[] | null;
            sender_email?: string | null;
            seq?: number | null;
            sources?: components["schemas"]["AnswerSources"] | null;
            tokens_in?: number | null;
            tokens_out?: number | null;
            tool_calls?: components["schemas"]["StoredToolCall"][] | null;
            turn_id?: string | null;
            type: "assistant_message";
        };
        AttachmentProgressFrame: {
            id?: string | null;
            message: string;
            seq?: number | null;
            type: "attachment_progress";
        };
        BackgroundResultReadyFrame: {
            chat_id: string;
            message_id: string;
            run_id: string;
            type: "background_result_ready";
        };
        BrainSource: {
            changed_at?: string | null;
            page_id: string;
            taught_by?: string | null;
            title: string;
            url?: string | null;
        };
        CancelFrame: {
            type: "cancel";
        };
        CancelResultFrame: {
            outcome: "delivered" | "turn_changed" | "published" | "no_runner" | "not_running";
            type: "cancel_result";
        };
        CancelledFrame: {
            id?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "cancelled";
        };
        CantHelp: {
            reason: string;
        };
        CardFilter: {
            origin?: string | null;
            text: string;
        };
        ClientFrame: components["schemas"]["UserMsgFrame"] | components["schemas"]["CancelFrame"] | components["schemas"]["SteerFrame"] | components["schemas"]["ApprovalDecisionFrame"] | components["schemas"]["QuestionAnswerFrame"] | components["schemas"]["PingFrame"];
        ConfirmationRequiredFrame: {
            attended?: boolean | null;
            budget: number;
            id?: string | null;
            reason: "tool_call_budget";
            seq?: number | null;
            turn_id?: string | null;
            type: "confirmation_required";
        };
        ContextClearedFrame: {
            client_msg_id?: string | null;
            created_at?: string | null;
            id?: string | null;
            message_id?: string | null;
            reason?: "length_limit" | null;
            sender_email?: string | null;
            seq?: number | null;
            type: "context_cleared";
        };
        ConversationArtifact: {
            artifact_id: string;
            comment_url?: string | null;
            head_version?: number | null;
            new_version?: number | null;
            roles: string[];
            share_id?: string | null;
            title: string;
            url?: string | null;
            version?: number | null;
        };
        DataAppCloseDirective: {
            render: "data_app_preview_close";
            slug: string;
        } & {
            [key: string]: unknown;
        };
        DataAppCredentialsDirective: {
            password?: string | null;
            render: "data_app_credentials";
            slug: string;
            url?: string | null;
        } & {
            [key: string]: unknown;
        };
        DataAppDirective: components["schemas"]["DataAppPreviewDirective"] | components["schemas"]["DataAppRefreshDirective"] | components["schemas"]["DataAppCloseDirective"] | components["schemas"]["DataAppCredentialsDirective"];
        DataAppPreviewDirective: {
            render: "data_app_preview";
            slug: string;
            url?: string | null;
        } & {
            [key: string]: unknown;
        };
        DataAppRefreshDirective: {
            render: "data_app_preview_refresh";
            slug: string;
        } & {
            [key: string]: unknown;
        };
        DoneFrame: {
            completion?: ("executor_end" | "not_submitted" | "unverified") | null;
            id?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "done";
        };
        ErrorFrame: {
            actions?: string[] | null;
            auto_respawn?: boolean | null;
            card_state?: string | null;
            cause?: string | null;
            client_msg_id?: string | null;
            fixed_by?: string | null;
            id?: string | null;
            kind: string;
            max_chars?: number | null;
            message?: string | null;
            message_id?: string | null;
            persisted?: boolean | null;
            reason?: string | null;
            request_id?: string | null;
            resumable?: boolean | null;
            retry_after_seconds?: number | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "error";
        };
        FollowUpTakenFrame: {
            id?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            turn_ids: string[];
            type: "follow_up_taken";
        };
        FrameSenderAgent: {
            id: string;
            name: string;
        };
        FullRefreshFrame: {
            id?: string | null;
            seq?: number | null;
            type: "full_refresh";
        };
        HistoryMessageFrame: {
            client_msg_id?: string | null;
            content: string;
            id?: string | null;
            message_id?: string | null;
            sender_agent?: components["schemas"]["FrameSenderAgent"] | null;
            sender_email?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "user_msg";
        };
        JsonValue: unknown;
        OutsideContentFrame: {
            id?: string | null;
            seq?: number | null;
            sources?: {
                [key: string]: components["schemas"]["JsonValue"];
            }[];
            tainted: boolean;
            type: "outside_content";
        };
        PingFrame: {
            type: "ping";
        };
        PongFrame: {
            turn_in_flight?: boolean | null;
            type: "pong";
        };
        Question: {
            header?: string | null;
            multiSelect?: boolean | null;
            options?: components["schemas"]["QuestionOption"][];
            question: string;
        } & {
            [key: string]: unknown;
        };
        QuestionAnswerFrame: {
            answers?: {
                [key: string]: string;
            } | null;
            dismissed?: boolean | null;
            request_id: string;
            type: "question_answer";
        };
        QuestionAnswerRefusedFrame: {
            reason: string;
            request_id: string;
            type: "question_answer_refused";
        };
        QuestionOption: {
            description?: string | null;
            label: string;
        } & {
            [key: string]: unknown;
        };
        QuestionRequestFrame: {
            attended?: boolean | null;
            id?: string | null;
            questions: components["schemas"]["Question"][];
            request_id: string;
            seq?: number | null;
            timeout_seconds: number;
            turn_id?: string | null;
            type: "question_request";
        };
        QuestionResolvedFrame: {
            answers?: {
                [key: string]: string;
            } | null;
            decision: "answered" | "dismissed" | "timeout" | "unattended" | "cancelled";
            id?: string | null;
            reason?: string | null;
            request_id: string;
            seq?: number | null;
            turn_id?: string | null;
            type: "question_resolved";
        };
        ReadyFrame: {
            computer_starting?: boolean | null;
            heartbeat?: boolean | null;
            id?: string | null;
            seq?: number | null;
            steering_supported?: boolean | null;
            turn_in_flight?: boolean | null;
            type: "ready";
        };
        RunnerReadyFrame: {
            id?: string | null;
            seq?: number | null;
            type: "runner_ready";
        };
        ServerFrame: components["schemas"]["ReadyFrame"] | components["schemas"]["AdmissionReadyFrame"] | components["schemas"]["RunnerReadyFrame"] | components["schemas"]["PongFrame"] | components["schemas"]["FullRefreshFrame"] | components["schemas"]["SessionRenamedFrame"] | components["schemas"]["HistoryMessageFrame"] | components["schemas"]["UserMessageAckFrame"] | components["schemas"]["UserMessageNackFrame"] | components["schemas"]["ErrorFrame"] | components["schemas"]["TokenFrame"] | components["schemas"]["ActivityFrame"] | components["schemas"]["AttachmentProgressFrame"] | components["schemas"]["ToolCallFrame"] | components["schemas"]["ToolResultFrame"] | components["schemas"]["AssistantMessageFrame"] | components["schemas"]["DoneFrame"] | components["schemas"]["CancelledFrame"] | components["schemas"]["TurnMergedFrame"] | components["schemas"]["FollowUpTakenFrame"] | components["schemas"]["CancelResultFrame"] | components["schemas"]["ConfirmationRequiredFrame"] | components["schemas"]["ApprovalRequestFrame"] | components["schemas"]["ApprovalResolvedFrame"] | components["schemas"]["QuestionRequestFrame"] | components["schemas"]["QuestionResolvedFrame"] | components["schemas"]["QuestionAnswerRefusedFrame"] | components["schemas"]["ApprovalDecisionRefusedFrame"] | components["schemas"]["TurnStateFrame"] | components["schemas"]["StandingInstructionFrame"] | components["schemas"]["SteerResultFrame"] | components["schemas"]["ContextClearedFrame"] | components["schemas"]["AdminChangeRequestFrame"] | components["schemas"]["AdminChangeResolvedFrame"] | components["schemas"]["AdminChangeDoneFrame"] | components["schemas"]["OutsideContentFrame"];
        SessionRenamedFrame: {
            chat_id: string;
            id?: string | null;
            seq?: number | null;
            title: string;
            type: "session_renamed";
        };
        SessionStatusFrame: {
            at: string;
            chat_id: string;
            outcome?: ("completed" | "error" | "budget" | "cancelled") | null;
            parked?: boolean | null;
            state: "idle" | "running" | "awaiting_approval" | "awaiting_answer";
            turn_id?: string | null;
            type: "session_status";
        };
        SourceClaim: {
            kind: string;
            origin?: string | null;
            query?: string | null;
            ref: string;
            refreshed_at?: string | null;
            share_id?: string | null;
            title?: string | null;
            url?: string | null;
            verified?: boolean | null;
            version?: number | null;
            why?: string | null;
        };
        StandingInstructionChange: {
            action: string;
            agent_id?: string | null;
            instruction_id?: string | null;
            message_id?: string | null;
            revision_id?: string | null;
            status: string;
            text?: string | null;
            turn_id?: string | null;
        } & {
            [key: string]: unknown;
        };
        StandingInstructionFrame: {
            changes: components["schemas"]["StandingInstructionChange"][];
            id?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "standing_instruction";
        };
        StatusStreamFrame: components["schemas"]["ReadyFrame"] | components["schemas"]["PongFrame"] | components["schemas"]["SessionStatusFrame"] | components["schemas"]["VoiceCallFrame"] | components["schemas"]["BackgroundResultReadyFrame"];
        SteerFrame: {
            client_msg_id: string;
            text: string;
            turn_id: string;
            type: "steer";
        };
        SteerResultFrame: {
            client_msg_id: string;
            id?: string | null;
            message_id?: string | null;
            reason?: string | null;
            seq?: number | null;
            status: "requested" | "delivered" | "rejected" | "unconfirmed";
            turn_id?: string | null;
            type: "steer_result";
        };
        StoredToolCall: {
            args?: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            interrupted?: boolean | null;
            reason?: string | null;
            tool?: string | null;
        } & {
            [key: string]: unknown;
        };
        TextPart: {
            text: string;
            type: "text";
        } & {
            [key: string]: unknown;
        };
        TokenFrame: {
            id?: string | null;
            seq?: number | null;
            text: string;
            turn_id?: string | null;
            type: "token";
        };
        ToolCallFrame: {
            approval?: ("allow" | "allow_session" | "deny" | "timeout" | "cancelled" | "unattended" | "superseded") | null;
            approval_action?: string | null;
            args: {
                [key: string]: components["schemas"]["JsonValue"];
            };
            emitted_at?: number | null;
            id?: string | null;
            seq?: number | null;
            tool: string;
            tool_use_id?: string | null;
            turn_id?: string | null;
            type: "tool_call";
        };
        ToolPart: {
            approval?: string | null;
            approval_action?: string | null;
            args?: {
                [key: string]: components["schemas"]["JsonValue"];
            };
            is_error?: boolean | null;
            result?: components["schemas"]["JsonValue"];
            state: "input-available" | "output-available" | "output-error";
            tool: string;
            tool_use_id: string;
            type: "tool";
        } & {
            [key: string]: unknown;
        };
        ToolResultFrame: {
            emitted_at?: number | null;
            id?: string | null;
            is_error?: boolean | null;
            result?: components["schemas"]["JsonValue"];
            seq?: number | null;
            tool?: string | null;
            tool_use_id?: string | null;
            turn_id?: string | null;
            type: "tool_result";
        };
        TurnMergedFrame: {
            id?: string | null;
            seq?: number | null;
            turn_id?: string | null;
            type: "turn_merged";
        };
        TurnStateFrame: {
            evidence?: string | null;
            exec_state?: ("pending" | "reserved" | "delivered" | "ambiguous" | "ended" | "quiesced") | null;
            id?: string | null;
            late?: boolean | null;
            outcome?: string | null;
            seq?: number | null;
            stop?: ("requested" | "confirmed" | "unconfirmed") | null;
            turn_id: string;
            type: "turn_state";
        };
        UserMessageAckFrame: {
            client_msg_id?: string | null;
            duplicate?: boolean | null;
            message_id?: string | null;
            state?: string | null;
            turn_id?: string | null;
            type: "user_message_ack";
        };
        UserMessageNackFrame: {
            client_msg_id?: string | null;
            message?: string | null;
            reason: string;
            type: "user_message_nack";
        };
        UserMsgFrame: {
            about?: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            admission_protocol?: 1;
            artifacts?: components["schemas"]["ArtifactAttachment"][] | null;
            client_msg_id?: string | null;
            selection?: {
                [key: string]: components["schemas"]["JsonValue"];
            } | null;
            text?: string;
            timezone?: string | null;
            type: "user_msg";
            working_copy?: components["schemas"]["WorkingCopy"] | null;
        };
        VoiceCallFrame: {
            agent_id?: string | null;
            agent_slug?: string | null;
            at?: string | null;
            call_id?: string | null;
            channel?: string | null;
            chat_session_id?: string | null;
            connected_at?: string | null;
            end_reason?: string | null;
            state?: string | null;
            type: "voice_call";
        } & {
            [key: string]: unknown;
        };
        WorkingCopy: {
            artifact_id: string;
            base_version: number;
            page?: components["schemas"]["WorkingCopyPage"];
            selected_step?: string;
            yaml: string;
        };
        WorkingCopyPage: {
            run_id?: string;
            summary?: string;
            tab: "diagram" | "readiness" | "runs" | "approvals" | "definition" | "settings";
            version?: number;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type ActivityFrame = components['schemas']['ActivityFrame'];
export type AdminChangeDoneFrame = components['schemas']['AdminChangeDoneFrame'];
export type AdminChangeRequestFrame = components['schemas']['AdminChangeRequestFrame'];
export type AdminChangeResolvedFrame = components['schemas']['AdminChangeResolvedFrame'];
export type AdmissionReadyFrame = components['schemas']['AdmissionReadyFrame'];
export type AnswerCard = components['schemas']['AnswerCard'];
export type AnswerSources = components['schemas']['AnswerSources'];
export type ApprovalDecisionFrame = components['schemas']['ApprovalDecisionFrame'];
export type ApprovalDecisionRefusedFrame = components['schemas']['ApprovalDecisionRefusedFrame'];
export type ApprovalRequestFrame = components['schemas']['ApprovalRequestFrame'];
export type ApprovalResolvedFrame = components['schemas']['ApprovalResolvedFrame'];
export type ArtifactAttachment = components['schemas']['ArtifactAttachment'];
export type AssistantMessageFrame = components['schemas']['AssistantMessageFrame'];
export type AttachmentProgressFrame = components['schemas']['AttachmentProgressFrame'];
export type BackgroundResultReadyFrame = components['schemas']['BackgroundResultReadyFrame'];
export type BrainSource = components['schemas']['BrainSource'];
export type CancelFrame = components['schemas']['CancelFrame'];
export type CancelResultFrame = components['schemas']['CancelResultFrame'];
export type CancelledFrame = components['schemas']['CancelledFrame'];
export type CantHelp = components['schemas']['CantHelp'];
export type CardFilter = components['schemas']['CardFilter'];
export type ClientFrame = components['schemas']['ClientFrame'];
export type ConfirmationRequiredFrame = components['schemas']['ConfirmationRequiredFrame'];
export type ContextClearedFrame = components['schemas']['ContextClearedFrame'];
export type ConversationArtifact = components['schemas']['ConversationArtifact'];
export type DataAppCloseDirective = components['schemas']['DataAppCloseDirective'];
export type DataAppCredentialsDirective = components['schemas']['DataAppCredentialsDirective'];
export type DataAppDirective = components['schemas']['DataAppDirective'];
export type DataAppPreviewDirective = components['schemas']['DataAppPreviewDirective'];
export type DataAppRefreshDirective = components['schemas']['DataAppRefreshDirective'];
export type DoneFrame = components['schemas']['DoneFrame'];
export type ErrorFrame = components['schemas']['ErrorFrame'];
export type FollowUpTakenFrame = components['schemas']['FollowUpTakenFrame'];
export type FrameSenderAgent = components['schemas']['FrameSenderAgent'];
export type FullRefreshFrame = components['schemas']['FullRefreshFrame'];
export type HistoryMessageFrame = components['schemas']['HistoryMessageFrame'];
export type JsonValue = components['schemas']['JsonValue'];
export type OutsideContentFrame = components['schemas']['OutsideContentFrame'];
export type PingFrame = components['schemas']['PingFrame'];
export type PongFrame = components['schemas']['PongFrame'];
export type Question = components['schemas']['Question'];
export type QuestionAnswerFrame = components['schemas']['QuestionAnswerFrame'];
export type QuestionAnswerRefusedFrame = components['schemas']['QuestionAnswerRefusedFrame'];
export type QuestionOption = components['schemas']['QuestionOption'];
export type QuestionRequestFrame = components['schemas']['QuestionRequestFrame'];
export type QuestionResolvedFrame = components['schemas']['QuestionResolvedFrame'];
export type ReadyFrame = components['schemas']['ReadyFrame'];
export type RunnerReadyFrame = components['schemas']['RunnerReadyFrame'];
export type ServerFrame = components['schemas']['ServerFrame'];
export type SessionRenamedFrame = components['schemas']['SessionRenamedFrame'];
export type SessionStatusFrame = components['schemas']['SessionStatusFrame'];
export type SourceClaim = components['schemas']['SourceClaim'];
export type StandingInstructionChange = components['schemas']['StandingInstructionChange'];
export type StandingInstructionFrame = components['schemas']['StandingInstructionFrame'];
export type StatusStreamFrame = components['schemas']['StatusStreamFrame'];
export type SteerFrame = components['schemas']['SteerFrame'];
export type SteerResultFrame = components['schemas']['SteerResultFrame'];
export type StoredToolCall = components['schemas']['StoredToolCall'];
export type TextPart = components['schemas']['TextPart'];
export type TokenFrame = components['schemas']['TokenFrame'];
export type ToolCallFrame = components['schemas']['ToolCallFrame'];
export type ToolPart = components['schemas']['ToolPart'];
export type ToolResultFrame = components['schemas']['ToolResultFrame'];
export type TurnMergedFrame = components['schemas']['TurnMergedFrame'];
export type TurnStateFrame = components['schemas']['TurnStateFrame'];
export type UserMessageAckFrame = components['schemas']['UserMessageAckFrame'];
export type UserMessageNackFrame = components['schemas']['UserMessageNackFrame'];
export type UserMsgFrame = components['schemas']['UserMsgFrame'];
export type VoiceCallFrame = components['schemas']['VoiceCallFrame'];
export type WorkingCopy = components['schemas']['WorkingCopy'];
export type WorkingCopyPage = components['schemas']['WorkingCopyPage'];
export type $defs = Record<string, never>;
export type operations = Record<string, never>;
