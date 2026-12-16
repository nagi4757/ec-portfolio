package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.payment.application.ClientSecret
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowSnapshot
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderEventSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

data class ScriptedFlow(
    val request: CreatePaymentFlowRequest,
    val status: PaymentFlowStatus = PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
    val amount: Long = request.amountJpy,
    val amountReceived: Long? = null,
    val liveMode: Boolean = false,
    val currency: String = "jpy",
    val metadataRequestKey: String = request.idempotencyKey,
    val sequence: Int = 0
)

data class ScriptedRefund(
    val id: String,
    val paymentFlowId: String,
    val amount: Long,
    val status: ProviderRefundStatus,
    val liveMode: Boolean = false,
    val orderId: String? = null,
    val paymentAttemptId: String? = null,
    val refundAttemptId: String? = null,
    val requestKey: String? = null
)

/**
 * A provider that behaves like PAY.JP did in test mode (ADR-004):
 * - the same key replays the same flow or refund;
 * - a cancel moves an unsettled flow to canceled and is refused otherwise;
 * - a lookup returns the flow with its client secret, and lists come newest first;
 * - a flow keeps `succeeded` after a refund, and a second refund of a refunded
 *   flow is refused with `already_refunded`;
 * - an event is known only once it was published, and answers 404 otherwise.
 *
 * Tests script what the network does on top of that: answers that replace the
 * provider's (nothing created), answers lost after the provider acted, gates that
 * hold a request on the wire, and lookups that fail.
 */
class ScriptedPaymentFlowProvider : PaymentFlowProvider {
    override val liveMode = false

    val creates = CopyOnWriteArrayList<CreatePaymentFlowRequest>()
    val gets = CopyOnWriteArrayList<String>()
    val cancels = CopyOnWriteArrayList<String>()
    val flowListings = AtomicInteger()
    val seenAtSend = CopyOnWriteArrayList<Map<String, Any?>>()

    /** Answers instead of the provider: no flow is created. */
    val nextCreateAnswers = CopyOnWriteArrayList<PaymentFlowCreateResult>()

    /** The flow is created, then this answer is all that comes back. */
    val lostCreateAnswers = CopyOnWriteArrayList<PaymentFlowCreateResult>()

    val refundCreates = CopyOnWriteArrayList<CreateProviderRefundRequest>()
    val refundGets = CopyOnWriteArrayList<String>()
    val refundListings = CopyOnWriteArrayList<String>()

    /** Answers instead of the provider: no refund is created. */
    val nextRefundAnswers = CopyOnWriteArrayList<ProviderRefundCreateResult>()

    /** The refund is created, then this answer is all that comes back. */
    val lostRefundAnswers = CopyOnWriteArrayList<ProviderRefundCreateResult>()

    @Volatile var onCreate: (CreatePaymentFlowRequest) -> Unit = {}
    @Volatile var createGate: CountDownLatch? = null
    @Volatile var createEntered = CountDownLatch(1)
    @Volatile var cancelAnswer: PaymentFlowCancelResult? = null
    @Volatile var lookupAvailable = true
    @Volatile var flowPageSize = 100

    /** Replaces a page of the flow list, by its cursor; null keeps the provider's page. */
    @Volatile var flowPageOverride: (String?) -> PaymentFlowPageResult? = { null }

    /** Runs after the provider created the refund, before any answer leaves. */
    @Volatile var afterRefundCreated: (ProviderRefundSnapshot) -> Unit = {}
    @Volatile var refundGate: CountDownLatch? = null
    @Volatile var refundEntered = CountDownLatch(1)
    @Volatile var refundStatusOnCreate = ProviderRefundStatus.SUCCEEDED
    @Volatile var refundLookupAvailable = true

    /** Replaces the answer of the flow's refund list. */
    @Volatile var refundListOverride: ProviderRefundListResult? = null

    val eventGets = CopyOnWriteArrayList<String>()
    @Volatile var eventLookupAvailable = true
    private val events = ConcurrentHashMap<String, ProviderEventSnapshot>()

    private val flows = ConcurrentHashMap<String, ScriptedFlow>()
    private val flowByKey = ConcurrentHashMap<String, String>()
    private val refunds = ConcurrentHashMap<String, ScriptedRefund>()
    private val refundByKey = ConcurrentHashMap<String, String>()
    private val sequence = AtomicInteger()
    private val refundLock = Any()

    fun reset() {
        creates.clear(); gets.clear(); cancels.clear(); flowListings.set(0); seenAtSend.clear()
        nextCreateAnswers.clear(); lostCreateAnswers.clear()
        refundCreates.clear(); refundGets.clear(); refundListings.clear()
        nextRefundAnswers.clear(); lostRefundAnswers.clear()
        onCreate = {}; createGate = null; createEntered = CountDownLatch(1)
        cancelAnswer = null; lookupAvailable = true; flowPageSize = 100; flowPageOverride = { null }
        afterRefundCreated = {}; refundGate = null; refundEntered = CountDownLatch(1)
        refundStatusOnCreate = ProviderRefundStatus.SUCCEEDED; refundLookupAvailable = true; refundListOverride = null
        flows.clear(); flowByKey.clear(); refunds.clear(); refundByKey.clear()
        eventGets.clear(); eventLookupAvailable = true; events.clear()
    }

    /** An event PAY.JP published about a resource; [publishedAs] lets a test publish something else. */
    fun publishEvent(
        id: String,
        type: String,
        resourceId: String,
        resourceObject: String = if (type.startsWith("refund.")) "payment_refund" else "payment_flow",
        liveMode: Boolean = false
    ): ProviderEventSnapshot =
        ProviderEventSnapshot(id, type, liveMode, resourceObject, resourceId).also { events[id] = it }

    fun refundOf(flowId: String) = refundsOf(flowId).single()

    fun flowCount() = flows.size
    fun statusOf(id: String) = flows.getValue(id).status
    fun secretOf(id: String) = "${id}_secret_scripted"
    fun setStatus(id: String, status: PaymentFlowStatus, amountReceived: Long? = null) =
        tamper(id) { it.copy(status = status, amountReceived = amountReceived) }
    fun tamper(id: String, change: (ScriptedFlow) -> ScriptedFlow) {
        flows.computeIfPresent(id) { _, flow -> change(flow) }
    }

    /** A flow the provider holds without our create answer, e.g. from another database. */
    fun injectFlow(flow: ScriptedFlow): String {
        val n = sequence.incrementAndGet()
        return "pfw_injected$n".also { flows[it] = flow.copy(sequence = n) }
    }

    fun flowsCarrying(requestKey: String) = flows.filterValues { it.metadataRequestKey == requestKey }.keys.toList()

    fun refundsOf(flowId: String) = refunds.values.filter { it.paymentFlowId == flowId }
    fun setRefundStatus(id: String, status: ProviderRefundStatus) = tamperRefund(id) { it.copy(status = status) }
    fun tamperRefund(id: String, change: (ScriptedRefund) -> ScriptedRefund) {
        refunds.computeIfPresent(id) { _, refund -> change(refund) }
    }

    /** A refund made outside this application, such as from the dashboard. */
    fun injectRefund(refund: ScriptedRefund) {
        refunds[refund.id] = refund
    }

    override fun create(request: CreatePaymentFlowRequest): PaymentFlowCreateResult {
        creates += request
        onCreate(request)
        createEntered.countDown()
        createGate?.let { check(it.await(15, TimeUnit.SECONDS)) { "the test never released the create" } }
        if (nextCreateAnswers.isNotEmpty()) return nextCreateAnswers.removeAt(0)
        val id = flowByKey.computeIfAbsent(request.idempotencyKey) {
            val n = sequence.incrementAndGet()
            "pfw_scripted$n".also { flows[it] = ScriptedFlow(request, sequence = n) }
        }
        if (lostCreateAnswers.isNotEmpty()) return lostCreateAnswers.removeAt(0)
        return PaymentFlowCreateResult.Created(snapshot(id))
    }

    override fun get(paymentFlowId: String): PaymentFlowLookupResult {
        gets += paymentFlowId
        if (!lookupAvailable || !flows.containsKey(paymentFlowId)) return PaymentFlowLookupResult.Unavailable
        return PaymentFlowLookupResult.Found(snapshot(paymentFlowId))
    }

    override fun cancel(paymentFlowId: String, idempotencyKey: String): PaymentFlowCancelResult {
        cancels += paymentFlowId
        cancelAnswer?.let { return it }
        val flow = flows[paymentFlowId] ?: return PaymentFlowCancelResult.REFUSED
        if (flow.status == PaymentFlowStatus.SUCCEEDED || flow.status == PaymentFlowStatus.CANCELED) {
            return PaymentFlowCancelResult.REFUSED
        }
        flows[paymentFlowId] = flow.copy(status = PaymentFlowStatus.CANCELED)
        return PaymentFlowCancelResult.ACCEPTED
    }

    override fun listFlows(startingAfter: String?): PaymentFlowPageResult {
        flowListings.incrementAndGet()
        if (!lookupAvailable) return PaymentFlowPageResult.Unavailable
        flowPageOverride(startingAfter)?.let { return it }
        return listFlowsUnscripted(startingAfter)
    }

    /** The provider's own page, without the script. */
    fun listFlowsUnscripted(startingAfter: String?): PaymentFlowPageResult {
        val newestFirst = flows.entries.sortedByDescending { it.value.sequence }.map { it.key }
        val from = startingAfter?.let { newestFirst.indexOf(it) + 1 } ?: 0
        val page = newestFirst.drop(from).take(flowPageSize)
        return PaymentFlowPageResult.Found(page.map(::snapshot), hasMore = from + page.size < newestFirst.size)
    }

    override fun createRefund(request: CreateProviderRefundRequest): ProviderRefundCreateResult {
        refundCreates += request
        refundEntered.countDown()
        refundGate?.let { check(it.await(15, TimeUnit.SECONDS)) { "the test never released the refund" } }
        if (nextRefundAnswers.isNotEmpty()) return nextRefundAnswers.removeAt(0)
        val refund = synchronized(refundLock) {
            refundByKey[request.idempotencyKey]?.let { return ProviderRefundCreateResult.Created(refundSnapshot(it)) }
            val moved = refundsOf(request.paymentFlowId).any {
                it.status != ProviderRefundStatus.FAILED && it.status != ProviderRefundStatus.CANCELED
            }
            if (moved) return ProviderRefundCreateResult.Rejected("already_refunded")
            val id = "pyr_scripted${sequence.incrementAndGet()}"
            refunds[id] = ScriptedRefund(
                id = id,
                paymentFlowId = request.paymentFlowId,
                amount = request.amountJpy,
                status = refundStatusOnCreate,
                orderId = request.orderId.toString(),
                paymentAttemptId = request.paymentAttemptId.toString(),
                refundAttemptId = request.refundAttemptId.toString(),
                requestKey = request.idempotencyKey
            )
            refundByKey[request.idempotencyKey] = id
            refundSnapshot(id)
        }
        afterRefundCreated(refund)
        if (lostRefundAnswers.isNotEmpty()) return lostRefundAnswers.removeAt(0)
        return ProviderRefundCreateResult.Created(refundSnapshot(refund.id))
    }

    override fun getRefund(refundId: String): ProviderRefundLookupResult {
        refundGets += refundId
        if (!refundLookupAvailable || !refunds.containsKey(refundId)) return ProviderRefundLookupResult.Unavailable
        return ProviderRefundLookupResult.Found(refundSnapshot(refundId))
    }

    override fun listRefunds(paymentFlowId: String): ProviderRefundListResult {
        refundListings += paymentFlowId
        if (!refundLookupAvailable) return ProviderRefundListResult.Unavailable
        refundListOverride?.let { return it }
        return ProviderRefundListResult.Found(refundsOf(paymentFlowId).map { refundSnapshot(it.id) }, hasMore = false)
    }

    override fun getEvent(eventId: String): ProviderEventLookupResult {
        eventGets += eventId
        if (!eventLookupAvailable) return ProviderEventLookupResult.Unavailable
        return events[eventId]?.let { ProviderEventLookupResult.Found(it) } ?: ProviderEventLookupResult.NotFound
    }

    private fun snapshot(id: String): PaymentFlowSnapshot {
        val flow = flows.getValue(id)
        return PaymentFlowSnapshot(
            id = id,
            liveMode = flow.liveMode,
            amount = flow.amount,
            amountReceived = flow.amountReceived,
            currency = flow.currency,
            captureMethod = "automatic",
            status = flow.status,
            metadataOrderId = flow.request.orderId.toString(),
            metadataPaymentAttemptId = flow.request.paymentAttemptId.toString(),
            metadataRequestKey = flow.metadataRequestKey,
            clientSecret = ClientSecret(secretOf(id))
        )
    }

    private fun refundSnapshot(id: String): ProviderRefundSnapshot {
        val refund = refunds.getValue(id)
        return ProviderRefundSnapshot(
            id = id,
            liveMode = refund.liveMode,
            paymentFlowId = refund.paymentFlowId,
            amount = refund.amount,
            status = refund.status,
            metadataOrderId = refund.orderId,
            metadataPaymentAttemptId = refund.paymentAttemptId,
            metadataRefundAttemptId = refund.refundAttemptId,
            metadataRequestKey = refund.requestKey
        )
    }
}
